import tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
import core,card_mode as cm

class CardTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.tex=SimpleNamespace(m_TextureFormat=25,m_Height=32,m_Width=32,m_MipCount=6,
                                 get_image_data=lambda:bytes(32*32+16*16+8*8+3*16))

    def test_names_packs_and_evolutions(self):
        rows=[('기백의 타천사 올리비에','전설의 개막',['101041100','101041101']),('고결한 흑익 올리비에','운명을 잇는 이야기',['108041200',None])]
        self.assertEqual(cm.search(rows,'올리비에'),rows)
        self.assertEqual(cm.search(rows,'전설의개막 올리'),rows[:1])
        self.assertEqual(cm.search(rows,'올리','운명을 잇는 이야기'),rows[1:])
        self.assertEqual(cm.search(rows,'101041101'),rows[:1])
        self.assertEqual(cm.search(rows,''),rows)

    def test_encode_resize_and_orientation(self):
        image=Image.new('RGB',(80,65),'red')
        image.paste('blue',(0,32,80,65))
        path=self.root/'다른 크기.png';image.save(path)
        raw=cm.encode(path,self.tex)
        path=self.root/'output.dds'
        path.write_bytes(cm.dds(self.tex,raw))
        self.assertEqual(cm.encode(path,self.tex),raw)
        pic=cm.upright(path)
        self.assertEqual(pic.size,(32,32))
        self.assertGreater(pic.getpixel((5,5))[0],240)
        self.assertGreater(pic.getpixel((5,27))[2],240)

    def test_export_does_not_overwrite(self):
        img=self.root/'ABC.dds'
        img.write_bytes(cm.dds(self.tex))
        item=dict(kind='dds',source=str(img),source_sha=core.digest(img.read_bytes()))
        before=img.read_bytes()
        self.assertEqual(cm.export(self.root,[item,item]),(2,0))
        self.assertEqual(img.read_bytes(),before)
        for name in ['ABC.png','ABC_1.png']:
            with Image.open(self.root/name) as result:
                self.assertEqual(result.format,'PNG')
                self.assertEqual(result.tobytes(),cm.upright(img).convert('RGBA').tobytes())

    def test_alpha(self):
        pixels=Image.new('RGBA',(3,1))
        pixels.putdata([(255,0,99,0),(10,20,30,127),(10,20,30,255)])
        tex=SimpleNamespace(image=pixels)
        slot=SimpleNamespace(key='abc',original=None,entry=None)
        with patch.object(cm,'leader_images',return_value=[('sample',pixels,tex)]),patch.object(cm,'unpack',return_value=(None,tex)):
            self.assertEqual(cm.export(self.root,[{},('card',slot,False)]),(2,0))
        for fn in self.root.glob('*.png'):
            with Image.open(fn) as result:self.assertEqual(result.tobytes(),pixels.tobytes())

    def test_activation_and_selection(self):
        lib=cm.Library.__new__(cm.Library)
        lib.home=self.root;lib.off=set()
        lib.slots={k:SimpleNamespace(key=k,applied=k=='a',skin=True) for k in 'abc'}
        lib.toggle('a');lib.toggle('b')
        self.assertEqual([x.key for x in lib.targets(None)],['a','c'])
        self.assertEqual([x.key for x in lib.targets({'a','b'},True)],['a'])
        self.assertEqual(cm.read(self.root/'disabled.json',[]),['a','b'])

    def test_transaction_recovers_on_failure(self):
        entries=[dict(name=cm.PREFIX+str(i),hash=k*26) for i,k in enumerate('AB')]
        manifest=self.root/'manifest';manifest.write_bytes(b'test')
        cat=core.Catalog(self.root,manifest,entries)
        plans=[]
        for i,e in enumerate(entries):
            target=cat.path(e);target.parent.mkdir();target.write_bytes(b'original')
            stage=self.root/str(i);stage.write_bytes(b'after')
            plans.append(dict(status='적용 준비 완료',target=str(target),stable_name=e['name'],staged=str(stage),before_sha=core.digest(b'original'),after_sha=core.digest(b'after')))
        real=core.shutil.copyfile
        def fail(src,dst,*args,**kwargs):
            if Path(src)==stage:raise OSError('test')
            return real(src,dst,*args,**kwargs)
        with patch.object(core,'guard_game_closed'),patch.object(core.shutil,'copyfile',fail):
            with self.assertRaises(OSError):core.apply_plan(cat,plans,self.root/'backup',compact=True)
        for e in entries:self.assertEqual(cat.path(e).read_bytes(),b'original')

