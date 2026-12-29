"""GPU preview for Spine triangles and an independently positioned input image."""

from math import exp, isfinite
from struct import pack

import moderngl as gl
from PySide6.QtCore import QBuffer, QIODevice, QPointF, Qt, Signal, QTimer
from PySide6.QtGui import QImage, QSurfaceFormat
from PySide6.QtOpenGLWidgets import QOpenGLWidget

SIZE = 1400
STRIDE = 8 * 4


def fit_frame(width, height):
    """Show the complete image in the square canvas, retaining its aspect ratio."""
    scale = SIZE / max(width, height)
    return scale, (SIZE - scale * width) / 2, (SIZE - scale * height) / 2


class _QtLoader:
    """Use Qt's actual GL library, including bundled software OpenGL on Windows."""

    @staticmethod
    def load_opengl_function(name):
        from PySide6.QtGui import QOpenGLContext

        return int(QOpenGLContext.currentContext().getProcAddress(name) or 0)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def release(self):
        pass


# All textures and vertex colors use premultiplied alpha. Keep the checker opaque.
BLENDS = {
    0: (gl.ONE, gl.ONE_MINUS_SRC_ALPHA),
    1: (gl.ONE, gl.ONE),
    2: (gl.DST_COLOR, gl.ONE_MINUS_SRC_ALPHA),
    3: (gl.ONE, gl.ONE_MINUS_SRC_COLOR),
}

VERTEX = """#version 330 core
in vec2 position;
in vec2 uv;
in vec4 color;
uniform vec2 origin;
uniform vec2 stepXY;
out vec2 texCoord;
out vec4 tint;
void main() {
    gl_Position = vec4(origin + position * stepXY, 0., 1.);
    texCoord = uv;
    tint = color;
}
"""
FRAGMENT = """#version 330 core
uniform sampler2D atlas;
uniform float opacity;
uniform vec3 dark;
in vec2 texCoord;
in vec4 tint;
out vec4 pixel;
void main() {
    vec4 src = texture(atlas, texCoord);
    pixel = vec4(src.rgb * tint.rgb + max(vec3(0.), src.a - src.rgb) * dark,
                 src.a * tint.a) * opacity;
}
"""
CHECKER_VERTEX = """#version 330 core
void main() {
    gl_Position = vec4(gl_VertexID == 1 ? 3. : -1., gl_VertexID == 2 ? 3. : -1., 0., 1.);
}
"""
CHECKER_FRAGMENT = """#version 330 core
uniform float cell;
out vec4 pixel;
void main() {
    vec2 p = floor(gl_FragCoord.xy / cell);
    vec3 rgb = mix(vec3(29,32,38), vec3(36,39,46), mod(p.x+p.y, 2.));
    pixel = vec4(rgb / 255., 1.);
}
"""


def _decode(data, pma=False):
    image = QImage.fromData(data)
    if image.isNull():
        raise ValueError("이미지를 읽을 수 없습니다.")
    # For an already-premultiplied atlas the PNG's literal bytes are ready for GL.
    fmt = QImage.Format_RGBA8888 if pma else QImage.Format_RGBA8888_Premultiplied
    return image.convertToFormat(fmt)


class Canvas(QOpenGLWidget):
    moved = Signal(float, float, float)
    zoomChanged = Signal(int)
    gestureStarted = Signal()
    gestureFinished = Signal()
    initialized = Signal()
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        fmt = self.format()
        fmt.setVersion(3, 3)
        fmt.setProfile(QSurfaceFormat.CoreProfile)
        self.setFormat(fmt)
        self.setFocusPolicy(Qt.StrongFocus)
        self.rig = None
        self.mode = 0
        self.placement = (1.0, 0.0, 0.0)
        self._opacity = 0.5
        self._hand = self._playing = False
        self._drag = None
        self._zoom = 1.0
        self._pan = QPointF()
        from .resources import TextureStore

        # Keep the atlas intact even when a still replaces it in the preview.
        self._images = [None, None, None]  # atlas, input, comparison
        self.cache = TextureStore(_decode)
        self._dirty = set()
        self._bounds = (0.0, 0.0, SIZE)
        self._batches = []
        self._raw = b""
        self._ctx = None
        self._gl_error = ""
        self._ready = False
        self._textures = [None] * len(self._images)
        self._fbo = None
        self._resources = (
            "_mesh",
            "_layer",
            "_background",
            "_buffer",
            "_quad",
            "_shader",
            "_checker",
        )
        self._probe = QTimer(self)
        self._probe.setSingleShot(True)
        self._probe.timeout.connect(self.verify_ready)
        self.driver = "OpenGL 3.3 Core"

    @property
    def opacity(self):
        return self._opacity

    @opacity.setter
    def opacity(self, value):
        self._opacity = max(0.0, min(1.0, float(value)))
        self.update()

    @property
    def hand(self):
        return self._hand

    @hand.setter
    def hand(self, value):
        self._hand = bool(value)
        self._cursor()

    @property
    def playing(self):
        return self._playing

    @playing.setter
    def playing(self, value):
        self._playing = bool(value)
        self._cursor()

    def decoded(self, png, pma=False):
        return self.cache.decode(png, pma)

    @property
    def input_size(self):
        image = self._images[1]
        return (image.width(), image.height()) if image is not None else (0, 0)

    @property
    def ready(self):
        return self._ready and self.isValid() and not self._gl_error

    def atlas_part(self, region):
        from .parts import _unpack

        return _unpack(self._images[0], region, pma=self.rig.pma)

    def set_rig(self, rig, png):
        self._images[0] = self.decoded(png, rig.pma) if rig is not None else None
        self._dirty.add(0)
        self.rig = rig
        self._batches = []
        self._raw = b""
        self._clip = None
        self.update()

    def show_frame(self, clipName: str, t: float, elapsed=None):
        if self.rig is None:
            return
        if clipName != self._clip:
            bounds = self.rig.bounds(clipName)
            if not all(map(isfinite, bounds)) or bounds[2] <= 0:
                raise ValueError("모션 표시 범위가 올바르지 않습니다.")
            self._bounds = bounds
            self._clip = clipName
        self._raw, self._batches, _ = self.rig.buffers(clipName, t, elapsed)
        self._upload = True
        self.update()

    def set_input(self, png):
        self._images[1] = self.decoded(png) if png is not None else None
        self._dirty.add(1)
        self._cursor()
        self.update()

    def set_still(self, png):
        if png is None and self._images[2] is None:
            return
        self._images[2] = self.decoded(png) if png is not None else None
        self._dirty.add(2)
        self.update()

    def set_mode(self, mode):
        self.mode = mode
        self._cursor()
        self.update()

    def set_placement(self, s, x, y):
        if not all(map(isfinite, (s, x, y))) or s <= 0:
            raise ValueError(
                "원본 비율을 유지하는 양의 배율과 유효한 위치가 필요합니다."
            )
        self.placement = (s, x, y)
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._ready and not self._gl_error:
            self._probe.start(2500)

    def verify_ready(self):
        if self.isVisible() and not self._ready and not self._gl_error:
            self._fail(
                "OpenGL 3.3 화면을 만들 수 없습니다. 그래픽 드라이버와 원격 접속 상태를 확인하세요."
            )

    def _fail(self, message):
        if self._gl_error:
            return
        self._ready = False
        self._gl_error = str(message)
        self.failed.emit(self.driver + " · " + self._gl_error)

    def initializeGL(self):
        self._probe.stop()
        self._gl_error = ""
        try:
            self._initialize()
        except Exception as error:
            self._cleanup()
            self._fail("그래픽 초기화 실패 · " + str(error))
            return
        self._ready = True
        self.initialized.emit()

    def _initialize(self):
        # Bind this widget's current Qt context, including after reparenting.
        gl.init_context(_QtLoader())
        ctx = self._ctx = gl.get_context()
        self.driver = (
            str(ctx.info.get("GL_RENDERER", ""))
            + " · "
            + str(ctx.info.get("GL_VERSION", ""))
        )
        if ctx.version_code < 300:
            raise RuntimeError("OpenGL 3.0 이상이 필요합니다.")

        def shader(source):
            return (
                source
                if ctx.version_code >= 330
                else source.replace("#version 330 core", "#version 130", 1)
            )

        self._tex_limit = ctx.info["GL_MAX_TEXTURE_SIZE"]
        self.context().aboutToBeDestroyed.connect(self._cleanup)
        self._fbo = None
        self._checker = ctx.program(
            vertex_shader=shader(CHECKER_VERTEX),
            fragment_shader=shader(CHECKER_FRAGMENT),
        )
        self._background = ctx.vertex_array(self._checker, [])
        self._shader = ctx.program(
            vertex_shader=shader(VERTEX), fragment_shader=shader(FRAGMENT)
        )
        self._shader["atlas"].value = 0
        self._buffer = ctx.buffer(reserve=65536, dynamic=True)
        corners = ((0, 0), (1, 0), (0, 1), (1, 1))
        self._quad = ctx.buffer(
            b"".join(pack("<8f", u, v, u, v, 1, 1, 1, 1) for u, v in corners)
        )
        self._mesh, self._layer = [
            ctx.vertex_array(
                self._shader, [(buf, "2f 2f 4f", "position", "uv", "color")]
            )
            for buf in (self._buffer, self._quad)
        ]
        self._textures = [None] * len(self._images)
        self._dirty = set(range(len(self._images)))
        self._upload = True

    def _cleanup(self):
        self._ready = False
        if self._ctx is None:
            return
        try:
            self.makeCurrent()
            for obj in (
                *self._textures,
                *(getattr(self, key, None) for key in self._resources),
            ):
                if obj is not None:
                    try:
                        obj.release()
                    except Exception:
                        pass  # a lost context can no longer own valid handles
        finally:
            self._textures = [None] * len(self._images)
            for key in self._resources:
                setattr(self, key, None)
            self._ctx = self._fbo = None
            self.doneCurrent()

    def _sync_textures(self):
        for i in self._dirty:
            image = self._images[i]
            if self._textures[i] is not None:
                self._textures[i].release()
                self._textures[i] = None
            if image is not None:
                size = image.width(), image.height()
                if max(size) > self._tex_limit:
                    raise RuntimeError(
                        f"이미지 {size[0]} × {size[1]} · GPU 최대 크기 {self._tex_limit}px"
                    )
                tex = self._ctx.texture(size, 4, image.constBits())
                self._textures[i] = tex
                tex.repeat_x = tex.repeat_y = False
                tex.build_mipmaps()
                tex.filter = gl.LINEAR_MIPMAP_LINEAR, gl.LINEAR
        self._dirty.clear()

    def _draw_rig(self, ox, oy, sx, sy, *, reference=False):
        if self._upload:
            data = self._raw
            if data:
                self._buffer.orphan(max(self._buffer.size, len(data)))
                self._buffer.write(data)
            self._upload = False
        cx, cy, extent = self._bounds
        sx, sy = sx / extent, sy / extent
        self._shader["origin"].value = ox - cx * sx, oy - cy * sy
        self._shader["stepXY"].value = sx, sy
        self._shader["opacity"].value = 1.0
        self._textures[0].use()
        for blend, first, count, dark in self._batches:
            if count:
                self._shader["dark"].value = dark
                if (
                    reference
                    and blend == 1
                    and any(b[0] != 1 and b[2] for b in self._batches)
                ):
                    # A glow extends beyond the silhouette. Keep it out of the
                    # registration pass, but render it normally during playback.
                    continue
                self._ctx.blend_func = (
                    *BLENDS.get(blend, BLENDS[0]),
                    gl.ONE,
                    gl.ONE_MINUS_SRC_ALPHA,
                )
                self._mesh.render(gl.TRIANGLES, count, first)

    def _draw_image(self, ox, oy, sx, sy, tex, place, opacity):
        # The first uploaded row is the top of the image (v=0). Image coordinates
        # increase downward, Spine world coordinates upward.
        s, x, y = place
        self._shader["origin"].value = (
            ox + (x / SIZE - 0.5) * sx,
            oy - (y / SIZE - 0.5) * sy,
        )
        self._shader["stepXY"].value = (
            tex.width * s / SIZE * sx,
            -tex.height * s / SIZE * sy,
        )
        self._shader["opacity"].value = opacity
        self._shader["dark"].value = (0.0, 0.0, 0.0)
        tex.use()
        self._ctx.blend_func = (*BLENDS[0], gl.ONE, gl.ONE_MINUS_SRC_ALPHA)
        self._layer.render(gl.TRIANGLE_STRIP)

    def _draw_reference(self, *camera, reference=False):
        still = self._textures[2]
        if still is not None:
            self._draw_image(*camera, still, fit_frame(*still.size), 1.0)
        elif self._textures[0] is not None and self._batches:
            self._draw_rig(*camera, reference=reference)

    def paintGL(self):
        if not self._ready or self._ctx is None or self._gl_error:
            return
        try:
            self._paint()
        except Exception as exc:
            self._fail("미리보기 오류 · " + str(exc))

    def _paint(self):
        ctx = self._ctx
        target = self.defaultFramebufferObject()
        if self._fbo is None or self._fbo.glo != target:
            self._fbo = ctx.detect_framebuffer(target)
        self._fbo.use()
        w, h = self._fbo.size
        if not w or not h:
            return
        ctx.viewport = (0, 0, w, h)
        ctx.scissor = None
        ctx.enable_only(gl.NOTHING)
        self._checker["cell"].value = 14 * self.devicePixelRatioF()
        self._background.render(gl.TRIANGLES, 3)
        self._sync_textures()
        side = min(w, h)
        cx = w * 0.5 + self._pan.x() * side
        cy = h * 0.5 - self._pan.y() * side
        span = side * self._zoom
        left, right = max(0, round(cx - span / 2)), min(w, round(cx + span / 2))
        bottom, top = max(0, round(cy - span / 2)), min(h, round(cy + span / 2))
        if left >= right or bottom >= top:
            return
        ctx.scissor = (left, bottom, right - left, top - bottom)
        ctx.enable(gl.BLEND)
        camera = 2 * cx / w - 1, 2 * cy / h - 1, 2 * span / w, 2 * span / h
        if self.mode != 2:
            self._draw_reference(*camera)
        if self.mode in (1, 2) and self._textures[1] is not None:
            self._draw_image(
                *camera,
                self._textures[1],
                self.placement,
                self.opacity if self.mode == 1 else 1.0,
            )
        ctx.scissor = None
        ctx.disable(gl.BLEND)

    def resizeGL(self, w, h):
        # Qt may recycle the same framebuffer number with different dimensions.
        self._fbo = None

    def reference(self, *, motion_only=False):
        """Render only the active reference (pose or still) at the fit scale."""
        if (
            not self._ready
            or self._ctx is None
            or not self.isValid()
            or self.rig is None
        ):
            raise RuntimeError("원본 모션 미리보기가 준비되지 않았습니다.")
        self.makeCurrent()
        ctx = self._ctx
        target = color = None
        size = SIZE // 2
        try:
            self._sync_textures()
            color = ctx.renderbuffer((size, size), components=4)
            target = ctx.framebuffer(color)
            target.use()
            ctx.viewport = (0, 0, size, size)
            ctx.scissor = None
            ctx.enable_only(gl.BLEND)
            target.clear(0, 0, 0, 0)
            if motion_only:
                if self._textures[0] is not None and self._batches:
                    self._draw_rig(0.0, 0.0, 2.0, 2.0, reference=True)
            else:
                self._draw_reference(0.0, 0.0, 2.0, 2.0, reference=True)
            pixels = target.read(components=4)
        finally:
            ctx.disable(gl.BLEND)
            self._fbo = ctx.detect_framebuffer(self.defaultFramebufferObject())
            self._fbo.use()
            if target is not None:
                target.release()
            if color is not None:
                color.release()
            self.doneCurrent()
        # OpenGL readback starts at the bottom scanline. Return a detached,
        # top-down straight RGBA buffer, with no intermediate PNG.
        image = QImage(pixels, size, size, QImage.Format_RGBA8888_Premultiplied)
        straight = image.flipped(Qt.Vertical).convertToFormat(QImage.Format_RGBA8888)
        return size, size, bytes(straight.constBits())

    def reference_png(self) -> bytes:
        w, h, raw = self.reference()
        image = QImage(raw, w, h, QImage.Format_RGBA8888)
        output = QBuffer()
        output.open(QIODevice.WriteOnly)
        if not image.save(output, "PNG"):
            raise RuntimeError("원본 모션 프레임을 저장하지 못했습니다.")
        return bytes(output.data())

    def reset_view(self):
        self._zoom = 1.0
        self._pan = QPointF()
        self.zoomChanged.emit(100)
        self.update()

    def _side(self):
        return max(1, min(self.width(), self.height()))

    def _pan_to(self, point):
        limit = self._zoom / 2 + 0.25
        self._pan = QPointF(
            *(max(-limit, min(limit, v)) for v in (point.x(), point.y()))
        )
        self.update()

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if not delta:
            event.ignore()
            return
        factor = exp(max(-180, min(180, delta)) * 0.0012)
        zoom = min(12.0, max(0.1, self._zoom * factor))
        cursor = (
            event.position() - QPointF(self.width() / 2, self.height() / 2)
        ) / self._side()
        pan = cursor + (self._pan - cursor) * (zoom / self._zoom)
        self._zoom = zoom
        self._pan_to(pan)
        self.zoomChanged.emit(round(zoom * 100))
        event.accept()

    def _editable(self):
        return (
            not self.playing
            and not self.hand
            and self.mode in (1, 2)
            and self._images[1] is not None
        )

    def _cursor(self):
        if self._drag and self._drag[1]:
            shape = Qt.ClosedHandCursor
        elif self.hand or self.playing:
            shape = Qt.OpenHandCursor
        else:
            shape = Qt.SizeAllCursor if self._editable() else Qt.ArrowCursor
        self.setCursor(shape)

    def _move_input(self, delta):
        s, x, y = self.placement
        self.set_placement(s, x + delta.x(), y + delta.y())
        self.moved.emit(*self.placement)

    def mousePressEvent(self, event):
        if event.button() not in (Qt.LeftButton, Qt.MiddleButton):
            return super().mousePressEvent(event)
        pan = event.button() == Qt.MiddleButton or self.hand or self.playing
        if self._drag is None and (pan or self._editable()):
            self._drag = event.button(), pan, event.position()
            if not pan:
                self.gestureStarted.emit()
            self._cursor()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag is None:
            return super().mouseMoveEvent(event)
        button, pan, point = self._drag
        delta = (event.position() - point) / self._side()
        self._drag = button, pan, event.position()
        if pan:
            self._pan_to(self._pan + delta)
        elif self._editable():
            self._move_input(delta * (SIZE / self._zoom))

    def mouseReleaseEvent(self, event):
        if self._drag and self._drag[0] == event.button():
            if not self._drag[1]:
                self.gestureFinished.emit()
            self._drag = None
            self._cursor()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        steps = {
            Qt.Key_Left: (-1, 0),
            Qt.Key_Right: (1, 0),
            Qt.Key_Up: (0, -1),
            Qt.Key_Down: (0, 1),
        }
        if event.key() not in steps or self.playing or self._drag:
            return super().keyPressEvent(event)
        delta = QPointF(*steps[event.key()]) * (
            10 if event.modifiers() & Qt.ShiftModifier else 1
        )
        if self.hand:
            self._pan_to(self._pan + delta / self._side())
        elif self._editable():
            if not event.isAutoRepeat():
                self.gestureStarted.emit()
            self._move_input(delta)
        else:
            return super().keyPressEvent(event)
        event.accept()

    def keyReleaseEvent(self, event):
        if not event.isAutoRepeat() and event.key() in (
            Qt.Key_Left,
            Qt.Key_Right,
            Qt.Key_Up,
            Qt.Key_Down,
        ):
            self.gestureFinished.emit()
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        self._drag = None
        self.gestureFinished.emit()
        super().focusOutEvent(event)
