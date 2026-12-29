"""Link the working picture to a scene or to the same still in the reference slot."""

from dataclasses import replace

from .canvas import fit_frame
from .document import BITS, SCENES, by_kind


def working_picture(doc, original, scene):
    """Prefer the active mod's art over inherited or implicit game pictures."""
    wanted = "still" if scene == "vs" else "portrait"
    rows = doc.rows.values()
    canonical = by_kind(original, wanted)
    active = [r for r in rows if r.get("n") == doc.slot] if doc.slot else []
    for group in (active, rows):
        # Imported slots may tag several image variants with a single kind.
        # Prefer the exact canonical resource identified by the game inventory.
        if canonical:
            for row in group:
                if row["resource"] == canonical["resource"]:
                    return row
        picture = by_kind(group, wanted)
        if picture:
            return picture
        if wanted == "still" and (portrait := by_kind(group, "portrait")):
            return portrait
    return canonical


def matches_picture(row, doc):
    return (
        row is not None
        and row["name"] == doc.caption
        and row["files"]["input.png"] == doc.image
    )


class ImageLink:
    _comparison_key = None

    @property
    def comparing_stills(self):
        return self._comparison_key is not None

    def motion_input(self, doc, scene):
        """Only explicit 01 selections release a dropdown pin. File imports stay pinned."""
        if not self.image_link.isChecked():
            if not doc.image and self.image:
                return replace(doc, image=self.image, caption=self.picture_name.text())
            return doc
        if not doc.image or self._input_index < 0:
            return doc
        target = working_picture(doc, self.original, scene)
        if not target or matches_picture(target, doc):
            return doc
        # Retain manual positions in scenes where the old image is still the
        # default, without applying them to an unrelated picture.
        keep = {
            s
            for s in SCENES
            if matches_picture(working_picture(doc, self.original, s), doc)
        }
        mask = sum(BITS[s] for s in keep)
        return replace(
            doc,
            image=None,
            caption="",
            picture_pending=False,
            place=doc.place if self.scene_key in keep else None,
            other_places={s: p for s, p in doc.other_places.items() if s in keep},
            moved_mask=doc.moved_mask & mask,
            used_mask=doc.used_mask & mask,
        )

    def refresh_images(self, still=None):
        available = {r["resource"]: r for r in self.original}
        available.update(self.doc.rows)
        self.pictures = [r for r in available.values() if "input.png" in r["files"]]
        self.inputs.clear()
        self.inputs.addItems([r["name"] for r in self.pictures])
        if self.doc.image:
            pic = next((r for r in self.pictures if matches_picture(r, self.doc)), None)
        else:
            pic = working_picture(self.doc, self.original, self.scene_key)
        image = self.doc.image or (pic and pic["files"]["input.png"])
        self._input_index = next(
            (i for i, row in enumerate(self.pictures) if row is pic), -1
        )
        self.inputs.setCurrentIndex(self._input_index)
        self.inputs.setToolTip(pic["resource"] if pic else "")
        self.picture_name.setText(
            self.doc.caption or (pic["name"] if pic else "입력 이미지 없음")
        )
        if self.image is not image:
            self.cancel_fit()
            self._image_key = object()
            self._fit_skipped = None
            self.image = image
            self.canvas.set_input(image)
        self.set_comparison(still)

    def load_input(self, i):
        if not 0 <= i < len(self.pictures) or self.busy:
            return
        if not self.image_link.isChecked():
            return super().load_input(i)
        pic = self.pictures[i]
        n = self.row.get("n")
        source = self.row.get("origin", "원본")

        def show(still):
            png = pic["files"]["input.png"]
            target = 1 if still else 2
            if self._input_index == i:
                # Comparing the current picture is a view change. Keep its
                # motion positions, pending flags and undo/redo history intact.
                self.pause()
                self.set_comparison(still)
                self.show_tab(target)
            else:
                doc = self.doc.with_picture(png, pic["name"], self.scene_key)
                self.change(doc, tab=target, still=still)
            if not still:
                self.notice(
                    f"{source}에 같은 이미지가 없어 입력 이미지만 표시합니다 · {pic['name']}"
                )

        if n is None or not self.exists(n, self.backend.info):
            return show(None)
        rows = self.original if not n else self.backend.info["slots"][n - 1]
        # Many unrelated icons and thumbnails all have kind='image'.
        # The stable resource path identifies the actual counterpart.
        index = next(
            (j for j, r in enumerate(rows) if r["resource"] == pic["resource"]), None
        )
        if index is None:
            return show(None)
        if not n:
            return show(rows[index])

        def loaded(rows):
            if len(rows) != 1 or rows[0]["resource"] != pic["resource"]:
                raise ValueError("비교할 이미지 목록이 변경되었습니다.")
            if rows[0].get("sourceRevision", "") != self.row.get("sourceRevision", ""):
                raise ValueError(
                    "기준 모드의 저장본이 변경되었습니다. 다시 선택하세요."
                )
            show(rows[0])

        # Validate and decode just this picture off the UI thread. It never
        # enters the working slot's save set or replaces its atlas.
        self.fetch(n, loaded, indices=[index])

    def toggle_image_link(self, enabled):
        if self.rig and not self.busy:
            if not enabled:
                self.resume_motion_view()
            elif self.doc.image and self._input_index >= 0:
                self.load_input(self._input_index)

    def set_comparison(self, still):
        if still or self.comparing_stills:
            self.cancel_fit()
            self._fit_key = self._fit_skipped = None
            self._comparison_key = object() if still else None
            self.canvas.set_still(still["files"]["input.png"] if still else None)
        source = self.row.get("origin", "원본")
        if still:
            self.rig_note.setText(
                f"정지 이미지 비교 · {source} · {still['name']}\n재생하면 모션으로 돌아갑니다."
            )
            self.reset_position()
        else:
            self.rig_note.setText(source + " 모션 사용 중")

    def resume_motion_view(self):
        if self.comparing_stills:
            self.set_comparison(None)
            self.show_tab(self.tab)

    def fit_key(self):
        if self.comparing_stills:
            return self._comparison_key
        return super().fit_key()

    def reset_position(self):
        if not self.comparing_stills:
            return super().reset_position()
        self.cancel_fit()
        self._fit_key = self.fit_key()
        self.place(fit_frame(*self.canvas.input_size))
        self.fit_label.setText("정지 이미지 · 원본 비율로 전체 맞춤")

    def move_layer(self, s, x, y):
        if not self.comparing_stills:
            return super().move_layer(s, x, y)
        if not self.busy:
            self.cancel_fit()
            self.place((s, x, y))
            self.fit_label.setText("정지 이미지 비교용 위치")

    def split(self):
        self.resume_motion_view()
        super().split()

    def atlas_view(self):
        self.resume_motion_view()
        super().atlas_view()
