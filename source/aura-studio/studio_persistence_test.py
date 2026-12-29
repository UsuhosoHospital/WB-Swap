"""Synthetic storage regressions. All writes, including recycle simulations, stay in temp."""

import io
import json
import os
import threading
from concurrent.futures import CancelledError, ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import studio as st
import studio_save as save
import studio_recycle
from native_studio.backend import Backend, _save_files
from PIL import Image


def picture(color="red"):
    return st.png(Image.new("RGBA", (24, 12), color))


def sample(color="red"):
    return dict(
        resource="DDS/deadbeef.dds", name="deadbeef.dds", kind="image",
        origin="원본", files={"input.png": picture(color)},
    )


class Persistence(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.mods = self.temp / "mods"
        self.root = self.mods / ".wb-swap/leader-studio"
        self.folder = self.root / "1605/1"
        self.catalog = SimpleNamespace(labels={"1605": "테스트"})
        self.enterContext(patch.object(save, "ROOT", self.root))
        self.enterContext(patch.object(st.core, "HOME", self.temp/"app"))
        self.enterContext(patch.multiple(
            st, lid="1605", leader={"id": "1605", "name": "테스트"},
            variants=[], slot_error="", catalog=lambda: self.catalog, originals=lambda: [],
        ))
        self.enterContext(patch.object(studio_recycle, "recycle", self.recycle))
        self.store = Backend()

    def recycle(self, paths):
        for path in paths:
            self.assertTrue(path.resolve().is_relative_to(self.mods))
            dest = self.temp / "recycled" / path.relative_to(self.mods)
            dest.parent.mkdir(parents=True, exist_ok=True)
            path.rename(dest)

    def test_streamed_state_is_legacy_compatible_and_rebinds_after_save(self):
        result = self.store.save(1, [sample()])
        self.assertEqual(result.revision, result)
        state = (self.folder/result/"state.bin").read_bytes()
        meta, index = save._unpack(state)
        self.assertEqual(meta["revision"], "")
        start, length = index["0/input.png"]
        self.assertEqual(state[start:start+length], picture())
        self.assertEqual(self.store.validate(1, result.rows), result.rows)
        again = self.store.save(1, result.rows)
        self.assertNotEqual(again, result)
        self.assertEqual(self.store.load(1)[0]["sourceRevision"], again)
        self.assertEqual((self.folder/again/"deadbeef.dds").read_bytes(),
                         (self.folder/result/"deadbeef.dds").read_bytes())

    def test_changed_origin_blocks_overwrite_but_not_save_as(self):
        first = self.store.save(1, [sample()])
        old = self.store.load(1)
        other = Backend()
        other.save(1, [sample("blue")])
        with self.assertRaisesRegex(ValueError, "다른 번호"):
            self.store.save(1, old)
        copy = self.store.save(2, old)
        self.assertEqual(copy.rows[0]["files"]["input.png"], picture())
        self.assertEqual(other.load(1)[0]["files"]["input.png"], picture("blue"))
        self.assertEqual((self.folder/first/"deadbeef.dds").read_bytes(),
                         copy.rows[0]["sourceSnapshot"]["raw"])

    def test_deleted_origin_and_tampered_snapshot(self):
        old = self.store.save(1, [sample()]).rows
        Backend().delete(1)
        self.assertFalse((self.folder/"current.json").exists())
        copied = self.store.save(2, old)
        self.assertEqual(copied.rows[0]["files"], old[0]["files"])
        broken = dict(old[0], sourceSnapshot=dict(old[0]["sourceSnapshot"], raw=b"bad"))
        with self.assertRaisesRegex(ValueError, "기준 파일"):
            self.store.save(3, [broken])
        self.assertNotIn(3, save.versions("1605"))

    def test_saved_wb_override_is_visible_and_preserved(self):
        self.store.save(1, [sample()])
        item = st.core.studio_items(None, self.mods)[0]
        override = st.mod_slots.leader_override.location(item)
        override.parent.mkdir(parents=True)
        Image.new("RGBA", (24,12), "blue").save(override,"DDS")
        loaded = self.store.load(1)
        self.assertTrue(loaded[0]["sourceSnapshot"]["override"])
        with Image.open(io.BytesIO(loaded[0]["files"]["input.png"])) as png:
            self.assertEqual(png.getpixel((0,0)), (0,0,255,255))
        exact = override.read_bytes()
        stored = self.store.save(1,loaded)
        self.assertEqual((self.folder/stored/"deadbeef.dds").read_bytes(),exact)
        self.assertEqual(override.read_bytes(),exact)

    def test_imported_source_can_disappear_after_snapshot(self):
        self.mods.mkdir()
        source=self.mods/"deadbeef.dds"
        Image.new("RGBA",(24,12),"green").save(source,"DDS")
        raw=source.read_bytes()
        item=dict(source=str(source),stable_name="DDS/deadbeef.dds",kind="dds",
                  leader_id="1605",old_hash=source.stem,source_sha=st.core.digest(raw))
        st.variants.append(dict(folder=str(self.mods),items=[item]))
        session=Backend()
        snapshot=session.load(1)
        self.recycle([source])
        copied=session.save(2,snapshot)
        self.assertEqual(copied.rows[0]["sourceSnapshot"]["raw"],raw)
        self.assertFalse(source.exists())

    def test_changed_wb_override_requires_save_as(self):
        original=self.store.save(1,[sample()])
        item=st.core.studio_items(None,self.mods)[0]
        path=st.mod_slots.leader_override.location(item)
        path.parent.mkdir(parents=True)
        Image.new("RGBA",(24,12),"blue").save(path,"DDS")
        with self.assertRaisesRegex(ValueError,"다른 번호"):
            self.store.save(1,original.rows)
        copied=self.store.save(2,original.rows)
        self.assertEqual(copied.rows[0]["files"],original.rows[0]["files"])
        self.assertEqual(save.current("1605",1),original)

    def test_payload_damage_preserves_current_version_and_older_backup(self):
        first=self.store.save(1,[sample()])
        second=self.store.save(1,[sample("purple")])
        path=self.folder/second/"state.bin"
        raw=path.read_bytes()
        path.write_bytes(raw[:30]+bytes([raw[30]^1])+raw[31:])
        with self.assertRaisesRegex(ValueError,"손상"):
            self.store.load(1)
        self.assertTrue(st.core.studio_items(None,self.mods)[0].get("studio_error"))
        self.store.history(1)
        restored=self.store.restore(1,first)
        self.assertEqual(restored.rows[0]["files"]["input.png"],picture())
        self.assertTrue(path.exists())

    def test_unrelated_damage_and_bad_metadata_cannot_be_overwritten(self):
        first = self.store.save(1,[sample()])
        self.store.save(2,[sample("blue")])
        (self.folder/first/"rows.json").write_text("[]")
        fresh = Backend()
        self.assertIn(1,fresh.info["slotErrors"])
        self.assertEqual(fresh.load(2)[0]["files"]["input.png"],picture("blue"))
        with self.assertRaises(ValueError):
            fresh.save(1,[sample()])
        fresh.save(3,[sample()])
        self.assertIn(3,save.versions("1605"))

    def test_corrupt_pointer_can_restore_without_editing_candidate(self):
        old = self.store.save(1,[sample()])
        self.store.save(1,[sample("green")])
        (self.folder/"current.json").write_bytes(b"")
        fresh = Backend()
        self.assertIn(1,fresh.info["slotErrors"])
        self.assertIn(old,{v["revision"] for v in fresh.history(1)})
        restored = fresh.restore(1,old)
        self.assertNotEqual(restored,old)
        self.assertEqual(fresh.load(1)[0]["files"]["input.png"],picture())
        self.assertNotIn(1,fresh.info["slotErrors"])
        self.assertTrue((self.folder/old/"state.bin").exists())

    def test_history_conflict_and_explicit_retention(self):
        versions = [self.store.save(1,[sample(c)]) for c in ("red","blue","green","purple")]
        self.store.history(1)
        current = Backend().save(1,[sample("cyan")])
        with self.assertRaisesRegex(ValueError,"변경"):
            self.store.restore(1,versions[0])
        before = self.store.history(1)
        self.assertEqual(len(before),5)
        self.assertEqual(self.store.prune(1,keep=2),3)
        after = self.store.history(1)
        self.assertEqual({v["revision"] for v in after},{current,versions[-1]})

    def test_history_refresh_cannot_authorize_a_stale_dialog(self):
        old=self.store.save(1,[sample()])
        self.store.save(1,[sample("blue")])
        stale=self.store.history(1)[0]["pointerToken"]
        latest=Backend().save(1,[sample("purple")])
        fresh=self.store.history(1)[0]["pointerToken"]
        self.assertNotEqual(stale,fresh)
        with self.assertRaisesRegex(ValueError,"변경"):
            self.store.restore(1,old,expected_token=stale)
        with self.assertRaisesRegex(ValueError,"변경"):
            self.store.prune(1,keep=2,expected_token=stale)
        self.assertEqual(save.current("1605",1),latest)
        self.assertTrue((self.folder/old).exists())

    def test_undo_or_refresh_cannot_overwrite_when_all_sources_were_replaced(self):
        old=self.store.save(1,[sample()])
        next_revision=Backend().save(1,[sample("purple")])
        self.store.refresh_slot(1)
        replacement=[sample("green")]  # no numeric origin remains on the row
        with self.assertRaisesRegex(ValueError,"대상"):
            self.store.save(1,replacement,expected_revision=old.revision)
        with self.assertRaisesRegex(ValueError,"대상"):
            self.store.delete(1,expected_revision=old.revision)
        self.assertEqual(save.current("1605",1),next_revision)
        token=self.store.history(1)[0]["pointerToken"]
        restored=self.store.restore(1,old.revision,expected_token=token)
        with self.assertRaisesRegex(ValueError,"대상"):
            self.store.save(1,replacement,expected_revision=next_revision.revision)
        self.assertEqual(save.current("1605",1),restored.revision)
        self.assertEqual(self.store.save(2,replacement,expected_revision="").rows[0]["files"],
                         replacement[0]["files"])

    def test_queued_write_cannot_overwrite_just_committed_destination(self):
        before=self.store.save(1,[sample()])
        entered=threading.Event()
        waiting=threading.Event()
        release=threading.Event()
        prepare=save._prepare

        def hold(*args,**kwargs):
            entered.set()
            self.assertTrue(release.wait(10))
            return prepare(*args,**kwargs)

        def queued():
            waiting.set()
            return self.store.save(1,[sample("green")],expected_revision=before.revision)

        with patch.object(save,"_prepare",hold),ThreadPoolExecutor(2) as pool:
            first=pool.submit(self.store.save,1,[sample("blue")],expected_revision=before.revision)
            try:
                self.assertTrue(entered.wait(5))
                second=pool.submit(queued)
                self.assertTrue(waiting.wait(5))
            finally:
                release.set()
            latest=first.result(timeout=10)
            with self.assertRaisesRegex(ValueError,"대상"):
                second.result(timeout=10)
        self.assertEqual(save.current("1605",1),latest)

    def test_external_pointer_during_encode_is_not_overwritten(self):
        old=self.store.save(1,[sample()])
        self.store.save(1,[sample("blue")])
        stage=save._stage_change
        def external(folder,record):
            pending=stage(folder,record)
            st.core.write_json(folder/"current.json",{"revision":old.revision})
            return pending
        with patch.object(save,"_stage_change",external),self.assertRaisesRegex(ValueError,"동안"):
            self.store.save(1,[sample("purple")])
        self.assertEqual(save.current("1605",1),old)
        self.assertFalse(list(self.folder.glob("*.pending")))

    def test_cancel_during_write_at_fence_and_never_after_commit(self):
        old=self.store.save(1,[sample()])
        marker=(self.folder/"change.json").read_bytes()
        before=set(self.folder.iterdir())
        state={"cancel":False,"commit":False}
        values=[]

        def check():
            self.assertFalse(state["commit"],"cancel was polled after commit")
            if state["cancel"]:
                raise CancelledError()

        def progress(value,message):
            self.assertFalse(state["commit"])
            self.assertTrue(isinstance(message,str) and message)
            self.assertTrue(0<=value<=100)
            values.append(value)
            if 75<=value<92 and state.get("interrupt"):
                state["cancel"]=True

        def start():
            if state.get("at_fence"):
                raise CancelledError()
            state.update(cancel=True,commit=True)

        for phase in ("interrupt","at_fence"):
            state.update(cancel=False,interrupt=phase=="interrupt",at_fence=phase=="at_fence")
            with self.subTest(phase=phase),self.assertRaises(CancelledError):
                self.store.save(1,[sample("blue")],cancel=check,progress=progress,begin_commit=start)
            self.assertFalse(state["commit"])
            self.assertEqual(set(self.folder.iterdir()),before)
            self.assertEqual((self.folder/"change.json").read_bytes(),marker)
            self.assertEqual(save.current("1605",1),old)
        values.clear()
        state.update(cancel=False,at_fence=False)
        latest=self.store.save(1,[sample("green")],cancel=check,progress=progress,begin_commit=start)
        self.assertTrue(state["commit"])
        self.assertEqual(values,sorted(values))
        self.assertEqual(values[-1],99)
        self.assertEqual(save.current("1605",1),latest)

    def test_native_ui_and_dds_never_resize_silently(self):
        original=self.store.save(1,[sample()])
        changed=dict(original.rows[0],files={"input.png":st.png(Image.new("RGBA",(12,24)))})
        with self.assertRaisesRegex(ValueError,"크기"):
            self.store.save(1,[changed])
        self.assertEqual(save.current("1605",1),original)
        row=dict(resource="UI/a_1605",name="a_1605",kind="image")
        entry=dict(name=row["resource"],hash="test",key=None)
        catalog=SimpleNamespace(resolve=lambda _:entry)
        tex=SimpleNamespace(m_Width=64,m_Height=32)
        with patch.object(st.core,"objects",return_value={row["name"]:tex}), \
                patch.object(save,"_encode",side_effect=AssertionError("resized")), \
                self.assertRaisesRegex(ValueError,"크기"):
            save._bundle(row,Image.new("RGBA",(32,64)),self.temp/"test.bundle",{},
                         lambda *a,**kw:(object(),entry),catalog,strict_size=True)

    def test_refresh_failure_is_not_a_failed_commit_or_delete(self):
        with patch.object(st,"info",side_effect=OSError("busy")):
            saved = self.store.save(1,[sample()])
        self.assertIn("busy",saved.refresh_error)
        self.assertEqual(saved.rows[0]["sourceRevision"],saved.revision)
        self.store.save(1,saved.rows)
        with patch.object(st,"info",side_effect=OSError("busy")):
            deleted = self.store.delete(1)
        self.assertIn("busy",deleted.refresh_error)
        self.assertNotIn(1,self.store.info["revisions"])
        self.assertFalse((self.folder/"current.json").exists())

    def test_notify_failure_rolls_back_and_double_failure_reports_commit(self):
        initial = self.store.save(1,[sample()])
        original = os.replace
        deny_restore = False
        pointer_writes = 0

        def fail(src,dst):
            nonlocal pointer_writes
            if Path(dst).name=="change.json":
                raise PermissionError("notification")
            if Path(dst).name=="current.json":
                pointer_writes+=1
                if deny_restore and pointer_writes==2:
                    raise PermissionError("restore")
            return original(src,dst)

        with patch.object(os,"replace",fail):
            with self.assertRaisesRegex(PermissionError,"notification"):
                self.store.save(1,[sample("blue")])
            self.assertEqual(save.current("1605",1),initial)
            deny_restore=True
            pointer_writes=0
            result=self.store.save(1,[sample("green")])
        self.assertIn("알림 실패",result.refresh_error)
        self.assertEqual(save.current("1605",1),result)
        self.assertEqual(self.store.load(1)[0]["files"]["input.png"],picture("green"))

    def test_cleanup_failure_preserves_original_error(self):
        with patch.object(save,"_prepare",side_effect=ValueError("prepare failed")), \
                patch.object(save.shutil,"rmtree",side_effect=PermissionError("locked")):
            with self.assertRaisesRegex(ValueError,"prepare failed") as caught:
                self.store.save(1,[sample()])
        self.assertTrue(any("locked" in note for note in caught.exception.__notes__))
        self.assertFalse((self.folder/"current.json").exists())

    def test_partial_directory_recycle_failure_restores_missing_files(self):
        first = self.store.save(1,[sample()])
        source = self.folder/first/"state.bin"
        before = source.read_bytes()

        def interrupted(paths):
            source.rename(self.temp/"partial.bin")
            raise OSError("could not move remaining files")
        with patch.object(studio_recycle,"recycle",interrupted):
            with self.assertRaisesRegex(ValueError,"그대로 유지"):
                self.store.delete(1)
        self.assertEqual(source.read_bytes(),before)
        self.assertEqual(save.current("1605",1),first)

    def test_load_cancellation_linked_read_only_and_manual_case(self):
        with self.assertRaises(CancelledError):
            self.store.load(0,cancel=lambda:True)
        raw = st.pack({"input.png":picture()})
        with patch.object(st,"originals",return_value=[sample()]), \
                patch.object(st,"game_response",return_value=(raw,"digest",{"name":"linked"})):
            row = self.store.load(0)[0]
        self.assertIn("미리보기",row["readOnly"])
        with self.assertRaisesRegex(ValueError,"미리보기"):
            self.store.save(1,[row])
        manual=dict(kind="class",name="class_1605",origin="직접 선택",
                    files={"A.ATLAS":b"Page.png\nsize:1,1", "PAGE.PNG":b"x", "A.SKEL":b"y"})
        self.assertEqual(_save_files(manual),{
            "class_1605.png":b"x","class_1605.atlas":b"class_1605.png\nsize:1,1",
            "class_1605.skel":b"y",
        })

    def test_resized_mip_count_and_encoded_length(self):
        for initial, expected in ((1,1),(2,2),(5,4)):
            tex=SimpleNamespace(m_Width=16,m_Height=16,m_MipCount=initial,m_TextureFormat=10,
                                m_StreamData=SimpleNamespace(size=0),save=lambda:None)
            image=Image.new("RGBA",(8,5))
            raw=save._encode(None,tex,image,self.temp,True)
            self.assertEqual(tex.m_MipCount,expected)
            self.assertEqual(len(raw),save._compressed_size((8,5),expected,71))
            self.assertEqual(tex.m_CompleteImageSize,len(raw))
        self.assertEqual(save._resized_mips((16,16),(128,64),5),8)
        with patch.object(save,"_large_rig_blocks",return_value=b"short"), \
                self.assertRaisesRegex(ValueError,"밉맵"):
            save._encode(None,tex,Image.new("RGBA",(5,3)),self.temp,True)

    def test_image_edits_use_custom_source_and_legacy_images_are_not_stretched(self):
        row=dict(resource="UI/a_1605", name="a_1605", kind="image")
        files={"input.png":picture()}
        item=dict(stable_name=row["resource"],leader_id="1605",old_hash="H",
                  source_sha=st.core.digest(b"synthetic"))
        source=save.source_snapshot(item,b"synthetic",files,1,"a"*32)
        changed=dict(row,origin="1+2",sourceRevision="a"*32,sourceSnapshot=source,
                     files={"input.png":picture("blue")})
        def bundle(row,image,path,files,rawasset,catalog,native,**kwargs):
            self.assertEqual(image.size,(24,12))
            self.assertEqual(native,(item,b"synthetic",False))
            path.write_bytes(b"new")
            return dict(source=path.name,old_hash="H")
        with patch.object(st,"originals",return_value=[row]),patch.object(save,"_bundle",bundle):
            self.store.save(2,[changed])
        tex=SimpleNamespace(m_Width=16,m_Height=16,m_TextureFormat=10,
                            m_StreamData=SimpleNamespace(size=0),save=lambda:None)
        def encode(path,_):
            with Image.open(path) as image:
                self.assertEqual(image.size,(16,16))
                self.assertEqual(image.getbbox(),(0,4,16,12))
            return b"synthetic"
        with patch.object(save.card_mode,"encode",encode):
            save._encode(None,tex,Image.new("RGBA",(24,12),"blue"),self.temp,False)

    def test_backup_index_reuses_manifests_without_trusting_unverified_bytes(self):
        root=self.temp/"backups"
        root.mkdir()
        source=root/"saved.bin"
        source.write_bytes(b"verified")
        data=self.temp/"dat"
        cat=SimpleNamespace(dat=data,path=lambda row:data/row["name"])
        plans=[dict(stable_name=name,target=str(data/name),backup=str(source)) for name in ("a","b")]
        (root/"session.json").write_text(json.dumps(dict(dat=str(data),plans=plans)))
        st._backup_index.cache_clear()
        with patch.object(st,"_preferences",return_value={"backup_directory":str(root)}), \
                patch.object(st,"read",wraps=st.read) as read:
            for name in ("a","b"):
                self.assertEqual(next(st._backup_files(cat,dict(name=name))),source)
            self.assertEqual(read.call_count,1)
            with self.assertRaises(ValueError):
                st._verified_from(cat,dict(name="a",size=8,hash="different"))


if __name__=="__main__":
    unittest.main()
