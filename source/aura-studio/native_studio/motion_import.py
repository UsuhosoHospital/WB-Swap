"""Stage motion selection and picture placement as one undoable edit."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)

from . import edits, layout, tools
from .document import BITS, SCENES, by_kind, kind
from .timeline import _clip_title


def track_changes(target, donor, names):
    from .motion import transfer_clips

    result = transfer_clips(target["files"], dict.fromkeys(names, donor["files"]))
    if not result["changes"]:
        raise ValueError(
            "바뀐 동작이 없습니다. 동일한 동작이거나 호환되는 동작이 없습니다."
        )
    row = dict(
        target,
        files=result["files"],
        motionTransfer=True,
        animationStart=result["animationStart"],
    )
    return row, result


def same_skeleton(a, b):
    def data(row):
        return next(v for k, v in row["files"].items() if k.lower().endswith(".skel"))

    return a is b or data(a) == data(b)


class MotionImport:
    def needs_picture_transfer(self):
        """A preview rig from the 01 selector does not supply the mod's artwork."""
        doc, scene = self.doc, self.scene_key
        if doc.mask & BITS[scene]:
            return False
        if doc.needs_atlas(scene):
            return True
        if not doc.slot or not self.exists(doc.slot, self.backend.info):
            return False
        return not by_kind(self.backend.info["slots"][doc.slot - 1], kind(scene))

    def transplant(self):
        self.pause()
        missing = self.needs_picture_transfer()
        d = QDialog(self)
        d.setWindowTitle("다른 모드 모션 이식")
        d.resize(460, 574)
        panel = QVBoxLayout(d)
        panel.addWidget(
            layout.label(SCENES[self.scene_key] + " · 동작 가져오기", "heading")
        )
        src = QComboBox()
        for n in self.choices(kind(self.scene_key)):
            src.addItem("원본" if not n else str(n) + "번 모드", n)
        if not missing and not self.row.get("n", 0) and src.count() > 1:
            src.setCurrentIndex(1)
        panel.addWidget(src)
        project = QCheckBox("입력 이미지를 분해해 선택한 모션에 배치")
        project.setChecked(missing)
        project.setEnabled(not missing)
        panel.addWidget(project)
        keep = self.unmatched_option()
        panel.addWidget(keep)
        note = layout.label("", wrap=True)
        panel.addWidget(note)
        all_box = QCheckBox("전체 선택")
        all_box.setChecked(True)
        panel.addWidget(all_box)
        choices = QListWidget()
        for clip in self.clips:
            name = clip["name"]
            item = QListWidgetItem(_clip_title(name)[1])
            item.setData(Qt.UserRole, name)
            item.setToolTip(name)
            item.setCheckState(Qt.Checked)
            choices.addItem(item)
        panel.addWidget(choices)
        actions = QDialogButtonBox()
        actions.addButton("취소", QDialogButtonBox.RejectRole)
        apply = actions.addButton("선택 동작 이식", QDialogButtonBox.AcceptRole)
        actions.accepted.connect(d.accept)
        actions.rejected.connect(d.reject)
        panel.addWidget(actions)

        def update():
            painting = project.isChecked()
            keep.setEnabled(painting)
            selected = sum(item.checkState() == Qt.Checked for item in items)
            all_box.setChecked(selected == len(items))
            apply.setEnabled(bool(selected) and (not painting or bool(self.image)))
            apply.setText("분해 후 이식" if painting else "선택 동작 이식")
            if painting:
                detail = "분해본이 없어 입력 그림을 사용합니다. " if missing else ""
                detail += "선택한 자세에서 보이는 부품을 배치합니다. 공용 부품은 다른 동작에도 반영됩니다."
                if not keep.isChecked():
                    detail += " 연결되지 않은 전용 부품은 투명해집니다."
                note.setText(detail if self.image else "먼저 입력 이미지를 선택하세요.")
            else:
                note.setText(
                    "현재 그림은 유지하고 체크한 동작만 가져옵니다. 뼈대가 다르면 호환되는 동작만 바뀝니다."
                )

        def check(on):
            with QSignalBlocker(choices):
                for item in items:
                    item.setCheckState(Qt.Checked if on else Qt.Unchecked)
            update()

        items = [choices.item(i) for i in range(choices.count())]
        all_box.clicked.connect(check)
        choices.itemChanged.connect(update)
        project.toggled.connect(update)
        keep.toggled.connect(update)
        update()
        status = d.exec()
        d.deleteLater()
        if status != QDialog.Accepted:
            return
        names = [
            item.data(Qt.UserRole) for item in items if item.checkState() == Qt.Checked
        ]
        if not names:
            return self.notice("동작을 선택하세요.")
        if project.isChecked():
            return self.apply_picture_motion(src.currentData(), names, keep.isChecked())
        self.apply_tracks(src.currentData(), names)

    def capture_pose(self, rig, base, clip, at):
        """Read the selected skeleton on the GL thread without replacing the editor view."""
        canvas = self.canvas
        swapped = rig is not self.rig or base is not self.display
        try:
            if swapped:
                canvas.set_rig(rig, base)
            name = clip["name"]
            # Some VS sequences start fully transparent. Use the first visible
            # sample in this clip, never another scene's coordinates.
            for t in dict.fromkeys(
                (at, *(clip["duration"] * x for x in (0, 0.25, 0.5, 0.75)))
            ):
                canvas.show_frame(name, t)
                if not rig.visible:
                    continue
                ref = canvas.reference(motion_only=True)
                if max(ref[2][3::4], default=0) > 40:
                    return ref, (rig.mesh_order, rig.bounds(name)), t
            raise ValueError(
                "선택한 동작에 보이는 부품이 없습니다. 다른 자세를 선택하세요."
            )
        finally:
            if swapped:
                canvas.set_rig(self.rig, self.display)
            self.draw_frame()

    def apply_picture_motion(self, n, names, keep=True):
        """Use ONE selected pose to paint the shared page, not one overwrite per clip."""
        doc, scene, target, image = self.doc, self.scene_key, self.row, self.image
        k = kind(scene)
        if not names:
            return self.notice("동작을 선택하세요.")
        missing = self.needs_picture_transfer()
        if not image:
            return self.notice("입력 이미지를 먼저 선택하세요.")
        if (
            missing
            and doc.slot
            and not doc.image
            and (
                self._input_index < 0
                or self.pictures[self._input_index].get("n") != doc.slot
            )
        ):
            return self.notice(
                "현재 모드에 사용할 입력 그림을 직접 선택하세요. 기존 작업을 유지합니다."
            )
        full_set = (
            missing
            and k not in doc.results
            and set(names) == {clip["name"] for clip in self.clips}
        )
        guard = self.guard.isChecked()
        current, at = self.clip["name"], self.t

        def prepare(rows, cmd):
            source = by_kind(rows, k)
            if not source:
                raise ValueError("선택한 모션이 없습니다.")
            # Only borrow a complete skeleton for a missing page. Never replace
            # an existing page, an earlier result, or a partial selection.
            row = source if full_set else target
            changes = None
            if not same_skeleton(row, source):
                cmd.progress(68, "동작과 뼈대 호환성 확인 중…")
                row, changes = track_changes(target, source, names)
                self.prepare_rows([row], cmd.check)
            rig = self.rigs.rig(row["files"])
            available = self.clips_for(rig, scene)
            clips = [c for c in available if full_set or c["name"] in names]
            if not clips:
                raise ValueError("선택한 장면에 이식할 동작이 없습니다.")
            return row, rig, clips, changes

        def capture(data):
            row, rig, clips, changes = data
            clip = next((c for c in clips if c["name"] == current), clips[0])
            basis = edits.atlas_png(row["files"])
            base = doc.results.get(k, basis)
            use_current = clip["name"] == current and same_skeleton(row, target)
            ref, meshes, t = self.capture_pose(
                rig, basis, clip, at if use_current else 0.0
            )
            manual = (
                doc.place
                if use_current and t == at and not self.comparing_stills
                else None
            )
            selected = [c["name"] for c in clips]

            def process():
                cmd = self.command
                cmd.progress(8, "입력 그림과 모션 위치 맞추는 중…")
                place = manual or tools.fit_info(ref, image, cancel=cmd.check)["place"]
                cmd.progress(24, "입력 그림을 분해해 부품에 배치하는 중…")
                png, touched, cleared = tools.place_on_motion(
                    rig,
                    base,
                    image,
                    place,
                    meshes,
                    selected,
                    keep_unmatched=keep,
                    guard=guard,
                    cancel=cmd.check,
                )
                cmd.progress(89, "모션 이식 결과 확인 중…")
                self.textures.decode(png, rig.pma)
                scope = BITS[scene]
                if k == "class":
                    for name in touched | cleared:
                        scope |= rig.usage.get(name, 0) & 3
                return doc.placed_motion(row, png, scope, scene), touched, cleared

            def finish(result):
                new, touched, cleared = result
                self.change(new, scene, tab=3)
                if self.clip["name"] != clip["name"]:
                    self.pick_clip(clip["name"])
                if self.t != t:
                    self.seek(t)
                if changes:
                    self.report_tracks(changes)
                self.notice(
                    f"입력 그림 배치 완료 · 부품 {len(touched)}개 · 투명 처리 {len(cleared)}개"
                    " · 모션 이식 결과를 확인한 뒤 저장하세요."
                )

            self.job("입력 그림을 배치하는 중…", process, finish)

        self.fetch(n, capture, indices=self.selected_indices(n, {k}), prepare=prepare)

    def apply_tracks(self, n, names):
        if self.needs_picture_transfer():
            return self.apply_picture_motion(n, names)
        target = self.row
        k = kind(self.scene_key)

        def prepare(rows, cmd):
            donor = by_kind(rows, k)
            if not donor:
                raise ValueError("선택한 모션이 없습니다.")
            cmd.progress(68, "선택한 동작 이식과 호환성 확인 중…")
            row, result = track_changes(target, donor, names)
            cmd.progress(90, "새 동작과 배치표 검증 중…")
            self.prepare_rows([row], cmd.check)
            return row, result

        def finish(data):
            row, result = data
            tab = 3 if self.doc.mask & BITS[self.scene_key] else 0
            self.change(self.doc.with_row(row), tab=tab, reset=True)
            self.report_tracks(result)
            skipped = sum(change.get("skipped", 0) for change in result["changes"])
            self.notice(
                f"동작 {len(result['changes'])}개 이식 · {len(result['skipped'])}개 제외 · 기존 트랙 유지 {skipped}건 · Ctrl+Z로 복귀"
            )

        self.fetch(n, finish, indices=self.selected_indices(n, {k}), prepare=prepare)

    def report_tracks(self, result):
        lines = []
        for entry in result["changes"]:
            lines.append(
                f"{entry['name']}   ·   기존 {entry['before']:.2f}초   /   가져온 동작 {entry['donor']:.2f}초   /   결과 {entry['after']:.2f}초"
            )
            if "ratio" in entry:
                lines.append(
                    f"  뼈 {entry['bones']}개 · 슬롯 {entry['slots']}개 · 시간 배율 {entry['ratio']:.3f}배"
                )
            else:
                lines.append("  전체 트랙 이식")
            lines.extend(
                "  기존 유지 · " + item["name"] + " · " + item["why"]
                for item in entry.get("kept", ())
            )
            lines.append(f"  결과 자세 {entry['samples']}회 확인")
        lines.extend(
            "제외 · 동일하거나 호환되지 않음 · " + key for key in result["skipped"]
        )
        self.details("\n".join(lines), "모션 이식 상세 결과")
