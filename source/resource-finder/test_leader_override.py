import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
import core, leader_override as lo, card_mode as cm, specialk_mods as sk, thumb_cache

class Replacement(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        ctx=patch.object(core,'HOME',self.root/'data')
        ctx.start();self.addCleanup(ctx.stop)
        self.src=self.root/'ABCD1234.dds'
        Image.new('RGBA',(512,128),'blue').save(self.src)
        self.item=dict(kind='dds',source=str(self.src),stable_name='DDS/'+self.src.name,source_sha=core.digest(self.src.read_bytes()),package='demo')
        self.pic=self.root/'example.png'
        Image.new('RGBA',(512,128),'green').save(self.pic)
    def test_replace(self):
        lo.replace(self.item,self.pic)
        self.assertEqual(core.digest(self.src.read_bytes()),self.item['source_sha'])
        self.assertEqual(next(cm.leader_images(self.item))[1].getpixel((0,0)),(0,128,0,255))
        plan=sk.prepare(self.root/'dest','1007',[self.item])
        self.assertEqual(plan['ops'][0]['source'],str(lo.location(self.item)))
        self.assertEqual(plan['ops'][0]['name'],self.src.name)
        with self.assertRaises(OSError):lo.replace(self.item,self.root/'missing.png')
        self.assertEqual(next(cm.leader_images(self.item))[1].getpixel((0,0)),(0,128,0,255))
    def test_wide(self):
        cache=thumb_cache.Thumbs(self.root/'thumb')
        for _ in range(2):
            self.assertEqual(cache.get('wide',(60,39),lambda:cm.upright(self.src)).size,(60,15))
    def test_connected(self):
        self.item['package']='Special K connected/1007'
        lo.replace(self.item,self.pic)
        dst=lo.location(self.item)
        old=dst.parent/'original'/self.src.name
        self.assertEqual(old.read_bytes(),self.src.read_bytes())
        self.assertEqual(lo.location(dict(self.item,source=str(old))),dst)
