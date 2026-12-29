"""Placement in source coordinates. Only translation and uniform scale are editable."""

import io
import time
from concurrent.futures import CancelledError
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QFileDialog
from . import edits, tools
from .document import BITS, by_kind, kind
from .jobs import Command


def read_picture(path):
    path = Path(path)
    with Image.open(path) as im:
        if max(im.size) > 16384 or im.width * im.height > 8192 * 8192:
            raise ValueError(
                "너무 큰 이미지입니다. 6,710만 픽셀 이내의 파일을 선택하세요."
            )
        if im.format == "PNG" and im.mode == "RGBA":
            im.verify()
            return path.read_bytes(), path.name
        buf = io.BytesIO()
        im.convert("RGBA").save(buf, "PNG")
        return buf.getvalue(), path.name


class Placement:
    def place(self, values):
        self.canvas.set_placement(*values)
        s, x, y = values
        self.xy.setText(f"X {x:.0f}  Y {y:.0f}")
        with QSignalBlocker(self.scale):
            self.scale.setValue(100 * s)

    def change_scale(self, percent):
        if not self.image or self.busy or self.playing:
            return
        s, x, y = self.canvas.placement
        w, h = self.canvas.input_size
        scale = percent / 100
        if abs(scale - s) < 0.000005:
            return
        self.move_layer(scale, x + (s - scale) * w / 2, y + (s - scale) * h / 2)

    def start_drag(self):
        self._drag = False

    def finish_drag(self):
        self._drag = None
        self.last_drag = 0

    def move_layer(self, s, x, y):
        if self.busy or not self.image:
            return
        self.cancel_fit()
        self._fit_key = self._fit_skipped = None
        before = self.snapshot()
        coalesce = (
            self._drag
            if self._drag is not None
            else time.monotonic() - self.last_drag < 0.4
        )
        if self._drag is not None:
            self._drag = True
        self.last_drag = time.monotonic()
        self.doc = self.doc.moved((s, x, y), self.scene_key)
        self.place(self.doc.place)
        self.fit_label.setText("지정한 위치 · 원본 비율 유지")
        self.record_edit(before, coalesce)

    def reset_position(self):
        if self.image:
            self.finish_drag()
            self.move_layer(1.0, 0.0, 0.0)

    def fit_key(self):
        if not self.image or not self.clip:
            return None
        return self.rig.token, self.clip["name"], self._fit_time_ms, self._image_key

    def placement_pending(self):
        key = self.fit_key()
        return bool(
            key
            and not self.doc.place
            and key != self._fit_key
            and key != self._fit_skipped
        )

    def cancel_fit(self):
        self._seek_fit.stop()
        if self.fit_command:
            self.fit_command.cancelled.set()
        self.fit_command = self._after_fit = None

    def apply_fit(self, info, force):
        if force:
            self.finish_drag()
            self.move_layer(*info["place"])
        else:
            self.place(info["place"])
        self._fit_key, self._fit_skipped = self.fit_key(), None
        message = (
            f"특징점 맞춤 · {info['inliers']}/{info['total']}개 일치"
            if info["method"] == "sift"
            else "윤곽 기준 맞춤 · 위치를 확인하세요"
        )
        self.fit_label.setText(message)
        self.fit_label.setToolTip(
            message + (" · 이전 결과 사용" if info.get("cached") else "")
        )

    def auto_fit(self, force=False, after=None):
        if not self.image:
            return self.notice("입력 이미지를 먼저 선택하세요.")
        if force:
            self.pause()
            self._fit_time_ms = round(self.t * 1000)
            if self.in_atlas or self.tab not in (1, 2):
                self.show_tab(1)
        key = self.fit_key()
        if not force and self.fit_command and self.fit_command.key == key:
            if after:
                self._after_fit = after
            return
        self.cancel_fit()
        if not force and key in self.alignments:
            self.apply_fit(self.alignments[key], False)
            if after:
                after()
            return
        if not self.canvas.ready:
            self.fit_label.setText("원본 화면 준비 중…")
            return
        try:
            pixels = self.canvas.reference()
        except Exception as e:
            self._fit_skipped = key
            self.fit_label.setText("맞춤 보류 · 위치 유지")
            return self.error(str(e))
        self.fit_label.setText("자동 맞춤 중…  Esc로 취소")
        self.fit_command = command = Command(self)
        command.key, command.force = key, force
        self._after_fit = after
        fut = self.fit_pool.submit(
            tools.fit_info, pixels, self.image, force, cancel=command.check
        )
        fut.add_done_callback(
            lambda f: None if self.closing.is_set() else self.fit_done.emit(command, f)
        )

    def finish_fit(self, command, future):
        if command is not self.fit_command or self.closing.is_set():
            return
        after, self._after_fit, self.fit_command = self._after_fit, None, None
        if self.fit_key() != command.key:
            return
        try:
            info = future.result()
            self.apply_fit(info, command.force)
            if not command.force:
                self.alignments[command.key] = info
                if len(self.alignments) > 32:
                    self.alignments.popitem(last=False)
        except CancelledError:
            return
        except Exception as e:
            self._fit_skipped = command.key
            self.fit_label.setText("맞춤 실패 · 수동 조정 가능")
            self.notice("맞춤 기준을 확인하세요 · " + str(e))
            return
        if after:
            after()

    def find_image(self, k):
        return by_kind(self.doc.rows.values(), k) or by_kind(self.original, k)

    def load_input(self, i):
        if 0 <= i < len(self.pictures):
            self.set_picture(self.pictures[i])

    def builtin(self, k):
        row = self.find_image(k)
        if row:
            self.set_picture(row)
        else:
            self.notice("이 이미지가 없습니다.")

    def set_picture(self, row):
        self.change(
            self.doc.with_picture(
                row["files"]["input.png"], row["name"], self.scene_key
            ),
            tab=1,
        )

    def choose_picture(self):
        return QFileDialog.getOpenFileName(
            self, "이미지 선택", "", "이미지 (*.png *.jpg *.jpeg *.webp *.dds *.bmp)"
        )[0]

    def open_picture(self, path=None):
        path = path or self.choose_picture()
        if not path:
            return

        def load():
            image, name = read_picture(path)
            self.command.check()
            self.textures.decode(image)
            return image, name

        self.job(
            "이미지 확인 중…",
            load,
            lambda x: self.change(self.doc.with_picture(*x, self.scene_key), tab=1),
        )

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if (
            self.rig
            and not self.busy
            and not self.some.isChecked()
            and len(urls) == 1
            and urls[0].isLocalFile()
        ):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.open_picture(event.mimeData().urls()[0].toLocalFile())
        event.acceptProposedAction()

    def patch_args(self):
        return (
            self.base,
            self.image,
            self.canvas.placement,
            (self.rig.mesh_order, self.rig.bounds(self.clip["name"])),
        )

    def projected(self, args, cmd, selection=None, guard=False):
        cache = self.last_projection
        if (
            not guard
            and cache
            and cache[0] == args
            and (
                selection is None
                or all(r["name"] in selection for r in self.rig.regions)
            )
        ):
            return cache[1:]
        touched = set()
        patch = tools.project(
            *args,
            selected=selection,
            guard=guard,
            pma=self.rig.pma,
            regions=self.rig.regions,
            uvs=self.rig.uvs,
            touched=touched,
            cancel=cmd.check,
        )
        if selection is None:
            cmd.check()
            self.textures.decode(patch)
        return patch, touched

    def atlas_view(self):
        self.pause()
        if self.in_atlas:
            return self.show_tab(self.tab)
        result = self.doc.results.get(kind(self.scene_key))

        def show(patch):
            self.parts_view.set_sources(
                self.rig.regions,
                self.base,
                patch,
                result,
                self.rig.visible,
                self.tab,
                pma=self.rig.pma,
                decoder=self.textures.decode,
            )
            self.in_atlas = True
            self.stage.setCurrentIndex(1)
            self.timeline.setEnabled(False)
            self.headers()
            self.notice(
                "분해본 보기 · 입력 이미지는 현재 자세에서 보이는 부품에 투영됩니다."
            )

        if not self.image or self._gl_failed:
            return show(None)
        if self.placement_pending() or self.fit_command:
            self.atlas_btn.setChecked(False)
            return self.auto_fit(after=self.atlas_view)
        args = self.patch_args()

        def ready(data):
            self.last_projection = (args, *data)
            show(data[0])

        if self.last_projection and self.last_projection[0] == args:
            return show(self.last_projection[1])
        self.job(
            "현재 모션의 부품을 확인하는 중…",
            lambda: self.projected(args, self.command),
            ready,
        )

    def split(self):
        if not self.image:
            return self.notice("이미지를 선택하세요.")
        if not self.selected:
            return self.notice("배치할 부품을 고르세요.")
        self.pause()
        if self.tab not in (1, 2) or self.in_atlas:
            self.show_tab(1)
        if self.placement_pending() or self.fit_command:
            return self.auto_fit(after=self.split)
        k = kind(self.scene_key)
        args = self.patch_args()
        base = self.doc.results.get(k, self.base)
        selection = self.selected.copy()
        guard = self.guard.isChecked()
        rig = self.rig

        def process():
            cmd = self.command
            cmd.progress(15, "선택한 부품에 이미지 배치 중…")
            patch, touched = self.projected(args, cmd, selection, guard)
            if not touched:
                raise ValueError(
                    "겹치는 부품이 없습니다. 위치와 부품 선택을 확인하세요."
                )
            cmd.progress(73, "기존 부품과 합치는 중…")
            png = tools.composite(base, patch, pma=rig.pma, cancel=cmd.check)
            self.textures.decode(png, rig.pma)
            return png, touched

        def done(data):
            png, touched = data
            scope = BITS[self.scene_key]
            if k == "class":
                for name in touched:
                    scope |= rig.usage.get(name, 0) & 3
            self.change(
                self.doc.placed(k, png, scope, consume_input=self.scene_key), tab=3
            )
            self.notice(
                f"현재 동작 {len(touched)}개 부품 배치 완료 · 기준 모션과 비교한 뒤 저장하세요."
            )

        self.job("현재 자세에 배치하는 중…", process, done)

    def replace_part(self):
        item = self.parts.currentItem()
        if not item:
            return
        self.pause()
        from PySide6.QtCore import Qt

        rig = self.rig
        region, name = rig.regions[item.data(Qt.UserRole)], item.text()
        path = self.choose_picture()
        if not path:
            return
        k = kind(self.scene_key)
        scope = 4 if k == "vs" else rig.usage.get(name, 0) or BITS[self.scene_key]
        target = (
            self.scene_key
            if scope & BITS[self.scene_key]
            else next(s for s, b in BITS.items() if scope & b)
        )
        base = self.doc.results.get(k, self.base)

        def process():
            png = edits.replace_region(
                base,
                region,
                read_picture(path)[0],
                pma=rig.pma,
                regions=rig.regions,
                uvs=rig.uvs,
                cancel=self.command.check,
            )
            self.textures.decode(png, rig.pma)
            return png

        def done(png):
            self.change(self.doc.placed(k, png, scope, part_name=name), target, 3)
            self.notice("부품 교체 완료 · 저장 전 모션을 확인하세요.")

        self.job("부품을 교체하는 중…", process, done)

    def export(self):
        if not self.selected:
            return self.notice("추출할 부품을 선택하세요.")
        self.pause()
        files = edits.with_png(self.row, self.display)["files"]
        pma = self.rig.pma
        if self.in_atlas:
            indexes = self.parts_view.grid.columns
            if len(indexes) > 1:
                from PySide6.QtWidgets import QInputDialog

                names = ("기준 모션", "입력 이미지", "모션 이식 결과")
                choices = [names[i] for i in indexes]
                answer, ok = QInputDialog.getItem(
                    self, "추출할 부품", "추출할 쪽을 선택하세요.", choices, 0, False
                )
                if not ok:
                    return
                index = names.index(answer)
            else:
                index = indexes[0]
            sources = (
                self.base,
                self.last_projection[1] if self.last_projection else None,
                self.doc.results.get(kind(self.scene_key)),
            )
            if not sources[index]:
                return self.notice("이 화면에는 추출할 부품이 없습니다.")
            files = edits.with_png(self.row, sources[index])["files"]
            pma = pma and index != 1
        folder = QFileDialog.getExistingDirectory(self, "추출 폴더 선택")
        if not folder:
            return
        selection = self.selected.copy()
        self.job(
            "부품 PNG 추출 중…",
            lambda: edits.export_parts(
                folder,
                files,
                self.rig.regions,
                selection,
                pma=pma,
                cancel=self.command.check,
            ),
            lambda path: self.notice("추출 완료 · " + str(path)),
        )
