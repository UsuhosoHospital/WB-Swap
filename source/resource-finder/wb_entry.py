"""Windowed portable entry point. Start the editor in its own process."""
import json
import os
import runpy
import sys
import traceback
from pathlib import Path

if __name__ == '__main__':
    if sys.argv[1:2] == ['--studio-check']:
        report = Path(sys.argv[2])
        try:
            import studio_recycle, feature_fit, studio_save, studio_cache, mod_slots
            from native_studio import editor, rig, motion
            import quickjs, moderngl, glcontext.wgl
            ctx = quickjs.Context()
            for source in rig._sources():ctx.eval(source)
            assert motion._editor_source() and ctx.eval('typeof loadRig') == 'function'
            cv, np = feature_fit._libraries()
            cv.SIFT_create()
            result = dict(cv=cv.__version__, numpy=np.__version__, recycle=True)
            if len(sys.argv) >= 4:
                os.environ['WB_STUDIO_GAME'] = str(Path(sys.argv[3]).resolve(strict=True))
                sys.argv[:] = [sys.argv[0], '1605', '--test']
                from native_studio.smoke import run
                result.update(run())
            report.write_text(json.dumps(result), encoding='utf-8')
        except Exception:
            report.write_text(traceback.format_exc(), encoding='utf-8')
            sys.exit(1)
    elif sys.argv[1:2] == ['--studio']:
        sys.argv.pop(1)
        runpy.run_module('native_app', run_name='__main__')
    else:
        runpy.run_module('app', run_name='__main__')
