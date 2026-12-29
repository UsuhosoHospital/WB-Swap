import json,sys
from pathlib import Path
CLASSES=('엘프','로얄','위치','드래곤','나이트메어','비숍','네메시스')
ASSETS=Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parent))/'assets'

def load_leaders():
    leaders=json.loads((ASSETS/'leaders.json').read_text(encoding='utf-8'))
    return sorted(leaders,key=lambda c:(c['classId'],c['releaseOrder'],int(c['id'])))

def visible_leaders(leaders,hide_male_animals=False,hide_unowned=False,owned_ids=None):
    owned=set(owned_ids or [])
    return [c for c in leaders if (not hide_male_animals or not c['hideWithMaleAnimal']) and (not hide_unowned or c['id'] in owned)]

def variants_for(items,leader_id):
    packages={}
    for item in items:
        if item.get('leader_id')!=leader_id or item.get('status')!='분류 완료':continue
        package=item.get('package') or str(Path(item['source']).parent.parent.resolve())
        packages.setdefault(package,{})
        name=item['stable_name'];existing=packages[package].get(name)
        if existing and existing['source_sha']!=item['source_sha']:raise ValueError('한 MOD 폴더에 같은 리소스의 서로 다른 파일이 있습니다: '+name)
        packages[package][name]=item
    unique={}
    for package,rows in sorted(packages.items()):
        ordered=sorted(rows.values(),key=lambda i:i['stable_name'])
        identity=tuple((i['stable_name'],i['source_sha']) for i in ordered)
        unique.setdefault(identity,dict(folder=package,items=ordered))
    return list(unique.values())

def missing_notice(items,plans):
    count=0
    for index,item in enumerate(items):
        plan=plans[index] if index<len(plans) else {}
        count+=plan.get('missing_count',len(item.get('resource_warning',{}).get('missing_resources',[])))
    if not count:return '',False
    if plans:
        applicable=len(plans)==len(items) and all(p.get('status') in ('적용 준비 완료','이미 적용됨') and not p.get('error') for p in plans)
    else:
        applicable=all(i.get('resource_warning',{}).get('applicable',False) for i in items if i.get('resource_warning',{}).get('missing_resources'))
    return f'필요한 파일 {count}개 부족 (모드 적용 {"가능" if applicable else "불가능"})',applicable
