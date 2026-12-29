import unittest
import updates

def release(tag,**kw):return dict(tag_name=tag,published_at='2026-12-10T00:00:00Z',draft=False,**kw)

class UpdateTests(unittest.TestCase):
    def test_portable_version_advances_once_per_change(self):
        from release_version import next_version
        old=dict(version='0.8.5',source_signature='first')
        self.assertEqual(next_version('0.8.5',old,'first'),'0.8.5')
        self.assertEqual(next_version('0.8.5',old,'changed'),'0.8.6')
        self.assertEqual(next_version('0.8.6',old,'changed'),'0.8.6')
    def test_numeric_order_and_prereleases(self):
        result=updates.newer_release([release('v0.6.9'),release('v0.6.10',prerelease=True)],'0.6.4')
        self.assertEqual(result['version'],'0.6.10');self.assertTrue(result['url'].endswith('/v0.6.10'))
    def test_same_old_drafts_and_unpublished_do_not_notify(self):
        draft=release('v9.0.0');draft['draft']=True
        unpublished=release('v8.0.0');unpublished['published_at']=None
        self.assertIsNone(updates.newer_release([release('v0.6.4'),release('v0.6.3'),draft,unpublished,release('garbage')],'0.6.4'))
    def test_untrusted_html_url_cannot_change_destination(self):
        r=release('WB_Swap_v0.6.5',html_url='https://example.com')
        self.assertEqual(updates.newer_release([r],'0.6.4')['url'],'https://github.com/UsuhosoHospital/WB-Swap/releases/tag/WB_Swap_v0.6.5')
    def test_no_result_and_invalid_current_version(self):
        self.assertIsNone(updates.newer_release([],'0.6.4'))
        self.assertIsNone(updates.newer_release([release('v1.0.0')],'unknown'))

if __name__=='__main__':unittest.main()
