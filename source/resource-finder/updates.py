"""Read published GitHub releases; downloading/installing remains user initiated."""
import json,re
from urllib.request import Request,urlopen

REPOSITORY='UsuhosoHospital/WB-Swap'
RELEASES_URL='https://github.com/'+REPOSITORY+'/releases'
API_URL='https://api.github.com/repos/'+REPOSITORY+'/releases?per_page=20'

def version_key(tag):
    match=re.fullmatch(r'(?:WB_Swap_)?v?(\d+)\.(\d+)\.(\d+)',str(tag))
    return tuple(map(int,match.groups())) if match else None

def newer_release(releases,current):
    current_key=version_key(current)
    if current_key is None:return None
    candidates=[]
    for release in releases:
        version=version_key(release.get('tag_name',''))
        if release.get('draft') or not release.get('published_at') or version is None or version<=current_key:continue
        # Prereleases are included: this app's public builds use that channel.
        candidates.append((version,release))
    if not candidates:return None
    version,release=max(candidates,key=lambda pair:pair[0])
    tag=release['tag_name'];url='https://github.com/'+REPOSITORY+'/releases/tag/'+tag
    return dict(version='.'.join(map(str,version)),url=url)

def check(current):
    request=Request(API_URL,headers={'Accept':'application/vnd.github+json','User-Agent':'WB-Swap/'+current})
    with urlopen(request,timeout=5) as response:
        releases=json.loads(response.read(1024*1024))
    return newer_release(releases,current)
