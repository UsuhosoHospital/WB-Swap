"""Synthetic package layouts shared by WB Swap and its studio."""
import sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'resource-finder'))
import core, mod_slots, studio_save, wb_workflow as wf


class SlotOrder(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        self.mods=self.home/'mods'
        self.studio=self.mods/'.wb-swap/leader-studio/1605'
        self.order=[str(self.mods/p) for p in 'abc']

    def rows(self,names):
        return [dict(leader_id='1605',status='분류 완료',stable_name='image',
                     source=str(self.mods/name/'AB/hash'),source_sha=core.digest(name.encode()))
                for name in names]

    def marker(self,n,order,stamp):
        core.write_json(self.studio/str(n)/'change.json',
                        dict(leader_id='1605',slot=n,action='delete',order=order,order_time=stamp,
                             removed=[str(Path(order[n-1])/'AB/hash')]))

    def test_fresh_cache_missing_middle_and_older_marker(self):
        self.marker(2,self.order,20)
        self.marker(1,self.order[::-1],10)
        rows=self.rows('ac')
        for row,name in zip(rows,'ac'):
            path=Path(row['source'])
            path.parent.mkdir(parents=True)
            path.write_bytes(name.encode())
        core.write_json(self.home/'settings/preferences.json',dict(mod_bundle_directory=str(self.mods)))
        core.write_json(self.home/'data/state/mod-library.json',rows)
        with patch.object(mod_slots,'profile',return_value=self.home),patch.object(core,'HOME',self.home),patch.object(studio_save,'ROOT',self.studio.parent):
            result=mod_slots.variants('1605')
        order=wf.studio_order(self.mods,'1605',self.order[::2])
        self.assertEqual(order,self.order)
        self.assertEqual(result,wf.ordered_variants(rows,'1605',order))
        self.assertEqual([v['items'] for v in result],[[rows[0]],[],[rows[1]]])
        self.assertEqual([Path(row['source']).read_bytes() for row in rows],[b'a',b'c'])

    def test_save_reserves_gap_and_restored_package_reclaims_number(self):
        rows=self.rows('acd')
        save=dict(self.rows('s')[0],studio_slot=2)
        wb=wf.ordered_variants(rows+[save],'1605',self.order)
        studio,skipped=mod_slots._place('1605',self.rows('abc'),rows,self.order,{2:'rev'})
        self.assertEqual(skipped,0)
        self.assertEqual([v['items'] for v in wb],[[rows[0]],[save],[rows[1]],[rows[2]]])
        self.assertEqual([v['items'] for v in studio],[[rows[0]],[],[rows[1]],[rows[2]]])
        restored=wf.ordered_variants(self.rows('abcd'),'1605',[v['folder'] for v in wb])
        self.assertEqual([v['items'] for v in restored],[[r] for r in self.rows('abcd')])

    def test_reused_gap_stays_pinned_after_rescan(self):
        self.marker(2,self.order,10)
        first=wf.ordered_variants(self.rows('acz'),'1605',self.order)
        self.assertEqual([v['items'] for v in first],[[r] for r in self.rows('azc')])
        order=wf.studio_order(self.mods,'1605',[v['folder'] for v in first])
        result=wf.ordered_variants(self.rows('abcz'),'1605',order)
        self.assertEqual([v['items'] for v in result],[[r] for r in self.rows('azcb')])


if __name__=='__main__':unittest.main()
