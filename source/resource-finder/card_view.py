"""WB Swap mode switch, shared selection/export, virtual card comparison grid."""
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import queue,thumb_cache,leader_override
from PIL import Image, ImageTk, ImageOps
from tkinterdnd2 import DND_FILES, TkinterDnD
import core, card_mode as cm, wb_workflow as workflow

BG='#191f29'; PANEL='#222c3a'; FG='#eaf0fa'; MUTED='#a0afc4'
GREEN='#89d9b5'; YELLOW='#ffd46c'; RED='#ff5669'; BLUE='#78acff'
FONT='맑은 고딕'

class Workspace:
    def __init__(self,a,middle,prefs):
        self.a=a
        self.card=False
        self.lib=None
        self.loading=None
        self.selection=set()
        self.leader_key=()
        self.out=prefs.get('extract_directory','')
        self.mode=0
        self.results=None
        self.disk=thumb_cache.Thumbs(core.HOME/'thumbs-v1')
        self.photos=OrderedDict()
        self.photo_pixels=0
        self.visible_thumbs=set()
        self.pool=ThreadPoolExecutor(2,thread_name_prefix='thumbnails')
        self.queue=queue.Queue()
        self.pending={}
        self.cells={}
        self.paint_id=None
        self.generation=0
        self.header=tk.Canvas(middle,height=44,highlightthickness=0,bg=BG)
        self.header.pack(fill='x',pady=(0,9))
        self.header.bind('<Configure>',self.head)
        self.header.bind('<Button-1>',self.switch_event)
        self.header.bind('<Motion>',lambda e:self.header.configure(cursor='hand2' if min(e.x,e.widget.winfo_width()-e.x)<self.bw else ''))
        self.bw=186
        self.detail_focus=False
        bar=ttk.Frame(middle)
        bar.pack(fill='x',pady=(0,5))
        self.btn(bar,'전체 선택',self.bulk_all)
        self.btn(bar,'선택 해제',self.bulk_clear)
        self.btn(bar,'선택 켜기',lambda:self.bulk_enabled(True))
        self.btn(bar,'선택 끄기',lambda:self.bulk_enabled(False))
        self.studio=tk.Button(bar,text='스킨 작업실',command=self.open_one,
            bg=YELLOW,fg='#101725',activebackground='#efba42',activeforeground='#101725',
            disabledforeground='#d9c599',relief='flat',font=(FONT,10,'bold'),padx=12,pady=5)
        self.studio_hover=False
        self.studio.bind('<Enter>',lambda e:self.style_studio(True))
        self.studio.bind('<Leave>',lambda e:self.style_studio(False))
        self.bulk_label=ttk.Label(bar,font=(FONT,10),foreground=GREEN)
        self.bulk_label.pack(side='left',padx=6)
        bar.bind('<Configure>',lambda e:self.bulk_count())
        self.bulk_count()
        self.footer=ttk.Frame(middle)
        self.footer.pack(side='bottom',fill='x',pady=(8,0))
        ttk.Style().configure('Mini.TButton',font=(FONT,10),padding=(6,5))
        self.folder=self.btn(self.footer,'추출 폴더 선택',self.pick)
        self.count=ttk.Label(self.footer,font=(FONT,10),foreground=GREEN)
        self.count.pack(side='left',padx=6)
        self.btn(self.footer,'선택 해제',self.clear)
        self.btn(self.footer,'PNG로',lambda:self.extract('png'),'right')
        ttk.Label(self.footer,text='선택 이미지 추출',font=(FONT,10)).pack(side='right',padx=5)
        self.ctrl=ttk.Label(self.footer,text='Ctrl + 클릭으로 복수 선택',font=(FONT,10),foreground=MUTED)
        self.footer.bind('<Configure>',self.footer_size)
        self.leaders=ttk.Frame(middle)
        self.leaders.pack(fill='both',expand=True)
        self.cards=ttk.Frame(middle)
        self.build_grid()
        self.update_count()
        a.root.bind('<Control-d>',self.clear)
        a.root.bind('<Escape>',self.clear)
        a.root.bind('<Control-a>',self.select_all)
        a.root.bind('<F1>',self.shortcuts)
        a.root.after(60,self.flush)

    def btn(self,parent,text,command,side='left'):
        w=ttk.Button(parent,text=text,style='Mini.TButton',command=command)
        w.pack(side=side,padx=2)
        return w

    def footer_size(self,event):
        if event.width>835:self.ctrl.pack(side='left',padx=7)
        else:self.ctrl.pack_forget()

    def head(self,event=None):
        h=self.header;w=h.winfo_width()
        h.delete('all')
        b=self.bw=min(192,max(144,int(w*.21)))
        for card,x,title in [(False,0,'리더 스킨 모드'),(True,w-b,'카드 스킨 모드')]:
            on=self.card==card
            h.create_rectangle(x+2,2,x+b-2,42,width=1 if on else 3,outline=FG if on else '#848b96',
                               fill='#9099a7' if on else BG,dash=() if on else (6,5))
            h.create_text(x+b//2,22,text=title+('' if on else ' 전환'),font=(FONT,-min(19,b//9),'bold'),fill='#101621' if on else '#959eac')
        legend=[('● 보유',GREEN),('● 비활성화',YELLOW),('● 미보유',MUTED),('왼쪽 클릭: 선택',GREEN),('오른쪽 클릭: 활성/비활성 전환',YELLOW)]
        if w-2*b<465:
            legend[-2:]=[('좌클릭 선택',GREEN),('우클릭 켜기/끄기',YELLOW)]
        x=0
        for text,color in legend:
            item=h.create_text(x,22,text=text,anchor='w',font=(FONT,-min(14,max(10,(w-2*b-22)//35))),fill=color,tags='legend')
            x=h.bbox(item)[2]+8
        if x-8>w-2*b-20:
            h.delete('legend')
            anchor='e' if self.card else 'center'
            pos=w-b-12 if self.card else w//2
            for y,text in [(12,'● 보유    ● 비활성화    ● 미보유'),(31,'좌클릭 선택    ·    우클릭 켜기/끄기')]:
                h.create_text(pos,y,text=text,anchor=anchor,font=(FONT,-12),fill=MUTED,tags='legend')
        else:h.move('legend',w-b-12-(x-8) if self.card else (w-x+8)//2,0)

    def switch_event(self,event):
        if event.x<self.bw:self.switch(False)
        elif event.x>self.header.winfo_width()-self.bw:self.switch(True)

    def switch(self,card):
        a=self.a
        if a.busy or self.card==card:return
        self.selection.clear()
        self.card=card
        self.detail_focus=False
        (a.leader_actions if card else a.card_actions).pack_forget()
        (a.card_actions if card else a.leader_actions).pack(fill='x')
        a.canvas.itemconfigure(a.window,height=max(760 if card else 1180,a.canvas.winfo_height()))
        a.canvas.yview_moveto(0)
        self.head()
        self.update_count()
        if card:
            self.leader_paths=(a.dat.get(),a.mod.get(),a.sk.get())
            self.leaders.pack_forget()
            self.cards.pack(fill='both',expand=True)
            self.entry.delete(0,tk.END)
            self.pack.set(cm.ALL)
            self.view(0)
            self.entry.focus_set()
            self.controls()
            self.schedule()
            self.sync()
        else:
            self.cards.pack_forget()
            self.cells.clear()
            self.prune()
            self.leaders.pack(fill='both',expand=True)
            a.render_files()
            a.root.after_idle(a.fit_roster_height)
            a.status.set('리더 스킨 모드 · 캐릭터를 선택하세요.')
            if self.leader_paths!=(a.dat.get(),a.mod.get(),a.sk.get()):
                a.inspect()
        for child in a.toggles.winfo_children():child.configure(state='disabled' if card else 'normal')
        a.filter_guide.configure(text='카드는 미보유 원본도 표시합니다.' if card else '켜면 미보유 아이콘을 표시합니다.')

    def shortcuts(self,event=None):
        messagebox.showinfo('단축키 보기',
            '클릭        이미지 또는 상세정보 행 선택\nCtrl + 클릭        복수 선택 / 개별 해제\nCtrl + A        현재 목록 전체 선택 (리더 아이콘 또는 상세 행)\n선택 켜기 / 선택 끄기        선택한 보유 스킨 일괄 변경 후 적용\nCtrl + D  /  Esc        선택 해제\n'
            '리더 아이콘 더블클릭        스킨 작업실 열기\n카드 또는 리더 상세 이미지 더블클릭        크게보기\nEsc        크게보기 닫기\n우클릭        선택한 묶음을 클릭한 스킨 기준으로 전환\n\n'
            'Enter        카드 검색 (빈칸은 전체)\n자세히 보기에서 스킨 칸에 이미지 드롭\n빈 스킨 칸 더블클릭        이미지 지정\n'
            'F1        단축키 보기',parent=self.a.root)

    def build_grid(self):
        top=ttk.Frame(self.cards);top.pack(fill='x')
        self.buttons=[self.btn(top,t,lambda m=m:self.view(m)) for m,t in enumerate(['자세히 보기','작게 보기','한 번에 보기'])]
        self.btn(top,'검색',self.search,'right')
        self.entry=tk.Entry(top,bg='#101722',fg=FG,insertbackground=FG,relief='flat',width=20,font=(FONT,11))
        self.entry.pack(side='right',fill='x',ipady=5,padx=5,expand=True)
        self.entry.bind('<Return>',self.search)
        self.pack=ttk.Combobox(top,values=[cm.ALL],width=18,state='readonly',font=(FONT,10))
        self.pack.set(cm.ALL);self.pack.pack(side='right',ipady=4)
        self.pack.bind('<<ComboboxSelected>>',self.search)
        info=ttk.Frame(self.cards);info.pack(fill='x',pady=7)
        self.hint=ttk.Label(info,foreground=MUTED,font=(FONT,10));self.hint.configure(width=1)
        self.total=ttk.Label(info,foreground=GREEN,font=(FONT,10));self.total.pack(side='right')
        self.refresh=self.btn(info,'새로고침',lambda:self.sync(force=True),'right')
        self.assign=self.btn(info,'이미지 지정(드래그 앤 드랍 가능)',self.choose,'right')
        for button in (self.refresh,self.assign):
            button.configure(width=0,padding=(5,5))
        self.hint.pack(side='left',fill='x',expand=True)
        self.hint.bind('<Configure>',lambda e:self.hint.configure(wraplength=max(1,e.width-4)))
        grid=ttk.Frame(self.cards);grid.pack(fill='both',expand=True)
        self.cv=tk.Canvas(grid,bg=BG,highlightthickness=0,yscrollincrement=1)
        self.scroll=ttk.Scrollbar(grid,orient='vertical',command=self.scroll_to)
        self.cv.configure(yscrollcommand=self.scroll.set)
        self.scroll.pack(side='right',fill='y')
        self.cv.pack(fill='both',expand=True,side='left')
        self.cv.bind('<Configure>',self.schedule)
        self.cv.bind('<Button-1>',self.click)
        self.cv.bind('<Double-Button-1>',self.enlarge)
        self.cv.bind('<Button-3>',self.toggle)
        self.cv.bind('<MouseWheel>',self.wheel)
        self.scroll.bind('<MouseWheel>',self.wheel)
        self.dnd=False
        try:
            TkinterDnD._require(self.a.root)
            self.cv.drop_target_register(DND_FILES)
            self.cv.dnd_bind('<<Drop>>',self.drop)
            self.dnd=True
        except (tk.TclError,RuntimeError,AttributeError):pass
        self.view(0)

    def controls(self):
        ready=self.lib is not None and not self.a.busy
        for key,button in self.a.card_buttons.items():
            needs_selection=key in ('selected','restore_selected')
            button.configure(state='normal' if ready and (not needs_selection or self.selection) else 'disabled')

    def paths(self):
        a=self.a
        return (a.dat.get(),a.backup.get(),a.mod.get(),a.sk.get())

    def preload(self,catalog=None):
        state=self.paths()
        if not state[0] or not Path(state[0]).is_dir():return
        if self.loading or (self.lib and self.state==state):return
        a=self.a
        notice='리더 확인 완료 · 카드 스킨을 불러오는 중입니다.'
        a.status.set(notice)
        def load():
            cat=catalog or core.Catalog.scan(state[0],a.log,mod=state[2])
            return cm.Library(cat,core.HOME/'cards',*state[1:])
        future=self.loading=self.pool.submit(load)
        self.loading_paths=state
        def finish():
            if self.loading is not future:return
            if not future.done():
                a.root.after(100,finish)
                return
            self.loading=None
            if state!=self.paths():return
            try:lib=future.result()
            except Exception as exc:
                a.status.set('카드 불러오기 실패 · 카드 모드에서 새로고침하세요 · '+str(exc))
                return
            self.state=state
            self.loaded(lib)
            if not self.card and a.status.get()==notice:
                a.status.set(f'리더 및 카드 확인 완료 · 보유 카드 스킨 {sum(bool(s.skin) for s in lib.slots.values()):,}개')
        a.root.after(100,finish)

    def loaded(self,lib):
        self.lib=lib
        packs=[cm.ALL]+list(dict.fromkeys(r[1] for r in lib.groups))
        self.pack['values']=packs
        if self.pack.get() not in packs:self.pack.set(cm.ALL)
        self.generation+=1
        if self.card:
            self.selection={k for k in self.selection if k[0] in lib.slots and (not k[1] or lib.slots[k[0]].skin)}
            self.update_count()
            self.report()
            self.filter()

    def sync(self,force=False,then=None):
        a=self.a
        if a.busy:return
        state=self.paths()
        previous=self.loading
        if previous and self.loading_paths==state and not force:
            a.status.set('카드 정보를 읽는 중입니다. 첫 대조에는 시간이 걸립니다.')
            return
        self.loading=None
        if self.lib and self.state==state and not force:
            if then:then()
            else:self.report();self.filter()
            return
        self.state=state
        self.total.configure(text='')
        self.cells.clear()
        self.lib=None
        self.controls()
        self.results=None
        self.schedule()
        if not state[0]:
            a.status.set('스팀/에픽 설치 폴더를 먼저 선택하세요.')
            return
        a.status.set('카드 정보를 읽는 중입니다. 첫 대조에는 시간이 걸립니다.')
        def worker():
            if previous:
                # Serialize writes to the shared card index on a forced refresh.
                from concurrent.futures import wait
                wait([previous])
            cat=core.Catalog.scan(state[0],a.log,mod=state[2])
            return cm.Library(cat,core.HOME/'cards',state[1],state[2],state[3],a.log)
        def done(lib):
            self.loaded(lib)
            if then:then()
        a.run(worker,done)

    def report(self):
        lib=self.lib
        count=sum(bool(s.skin) for s in lib.slots.values())
        on=sum(s.applied for s in lib.slots.values())
        linked=len(getattr(lib,'history_matches',()))
        extra=f' · 이전 목록 연결 {linked}개' if linked else ''
        self.a.status.set(f'카드 이미지 {len(lib.slots):,}개 · 보유 {count:,}개 · 직접 적용 {on:,}개 · 확인 필요 {len(lib.errors)}개{extra}   |   카드명 또는 확장팩명으로 검색하세요.')

    def search(self,event=None):
        if self.a.busy and self.lib:return
        self.clear()
        if self.lib:self.filter()
        elif not self.a.busy:self.sync()
        else:self.a.status.set('대조가 끝나면 검색 결과를 표시합니다.')

    def filter(self):
        self.results=cm.search(self.lib.groups,self.entry.get(),self.pack.get())
        self.total.configure(text=f'{len(self.results):,}종')
        self.cv.yview_moveto(0)
        self.schedule()

    def view(self,m):
        self.mode=m
        self.assign.configure(state='disabled' if m else 'normal')
        for i,b in enumerate(self.buttons):b.configure(style='Selected.Slot.TButton' if i==m else 'Mini.TButton')
        self.hint.configure(text=('교체할 스킨 칸에 이미지를 놓으세요.' if self.dnd else '스킨 칸을 선택하고 이미지 지정을 누르세요.') if not m else '카드 스킨 커스텀은 자세히 보기 모드에서만 됩니다.')
        self.schedule()

    def wheel(self,e):
        self.scroll_to('scroll',-int(e.delta/120)*105,'units')
        return 'break'

    def scroll_to(self,*args):
        self.cv.yview(*args)
        self.schedule()

    def schedule(self,event=None):
        if self.paint_id is None:self.paint_id=self.a.root.after_idle(self.paint)

    def paint(self):
        self.paint_id=None
        if not self.card:return
        cv=self.cv;w=cv.winfo_width();h=cv.winfo_height()
        if w<60:return
        cv.delete('all');self.cells={};self.shown=[]
        if not self.results:
            self.prune()
            cv.configure(scrollregion=(0,0,w,h))
            for y in range(1,h,105):cv.create_line(0,y,w,y,fill='#283342')
            text='검색 결과가 없습니다.'
            if self.results is None:
                text='카드 정보를 불러오는 중입니다.' if self.loading or self.a.busy else '설치 폴더를 확인하고 새로고침하세요.'
            cv.create_text(w//2,h//2,width=w-15,justify='center',font=self.a.scan_font,fill='#828d9e',text=text)
            return
        n=1<<self.mode
        group=w//n
        cell=group//4
        top=[36,28,6][self.mode]
        side=cell-(10 if n==1 else 5)
        rowh=side+top+(34 if n==1 else 7)
        rows=(len(self.results)+n-1)//n
        cv.configure(scrollregion=(0,0,w,max(h,rowh*rows)))
        first=max(0,int(cv.canvasy(0)//rowh))
        for r in range(first,min(rows,first+h//rowh+2)):
            y=r*rowh
            cv.create_line(0,y,w,y,fill='#354155')
            for g in range(n):
                idx=r*n+g
                if idx>=len(self.results):break
                name,pack,keys=self.results[idx]
                x=g*group
                if n==1:
                    cv.create_text(x+4,y+17,text=name,anchor='w',font=(FONT,12,'bold'),fill=FG)
                    cv.create_text(w-4,y+17,text=pack+'   ·   '+str(keys[0] or keys[1]),anchor='e',font=(FONT,10),fill=MUTED)
                elif n==2:
                    cv.create_text(x+2,y+14,text=name,anchor='w',justify='left',font=(FONT,10,'bold'),fill=FG)
                if g:cv.create_line(x,y+3,x,y+rowh-4,fill='#4b596c')
                for i in range(4):
                    if n in (1,2) and i>=2 and not keys[1]:
                        if n==2:
                            cv.create_text(x+i*cell+2+side//2,y+top+side//2,fill=MUTED,text='-',font=(FONT,9))
                        continue
                    skin=bool(i%2);k=keys[i//2];slot=self.lib.slots.get(k)
                    exists=slot and (not skin or slot.skin)
                    color=FG if not skin else MUTED if not exists else YELLOW if k in self.lib.off else GREEN
                    l=x+i*cell+2;t=y+top
                    rect=(l,t,l+side,t+side)
                    sel=(k,skin) in self.selection
                    cv.create_rectangle(*rect,fill=PANEL,outline=RED if sel else color if skin else '#374457',width=3 if sel else 1)
                    if slot:self.cells[rect]=(k,skin,name)
                    if exists:
                        tag=('card',self.generation,k,skin,side)
                        self.thumb(tag,lambda s=slot,b=skin:cm.card_image(s,b),side-5,lambda s=slot,b=skin:thumb_cache.card_key(s,b))
                        photo=self.photos.get(tag)
                        if photo:
                            self.shown.append(photo)
                            cv.create_image(l+side//2,t+side//2,image=photo)
                        else:cv.create_text(l+side//2,t+side//2,fill=MUTED,text='!' if tag in self.photos else '…')
                        if skin and slot.applied:
                            cv.create_rectangle(l+4,t+4,l+13,t+13,fill=GREEN,outline=BG)
                    else:cv.create_text(l+side//2,t+side//2,fill=MUTED,text='—' if not k else '미보유' if slot else '누락',font=(FONT,9))
                    if n==1:
                        label=('진화 전' if i<2 else '진화 후')+' · '+('스킨' if skin else '원본')
                        if skin and exists and k in self.lib.off:label+=' (비활성화)'
                        cv.create_text(l+side//2,t+side+14,text=label,fill=color,font=(FONT,10))
        self.prune()

    def thumb(self,tag,get,size,identity=None):
        if tag in self.photos:
            self.photos.move_to_end(tag)
            return
        if tag in self.pending:return
        output=self.queue
        def task():
            try:
                image=self.disk.get(identity or tag,size,get)
            except Exception:image=None
            output.put((tag,image))
        self.pending[tag]=self.pool.submit(task)

    def prune(self):
        visible={('card',self.generation,k,b,r[2]-r[0]) for r,(k,b,_) in self.cells.items()}
        self.visible_thumbs=visible
        for tag,future in list(self.pending.items()):
            if tag[0]=='card' and tag not in visible and future.cancel():del self.pending[tag]

    def flush(self):
        dirty=False
        for _ in range(50):
            try:tag,image=self.queue.get_nowait()
            except queue.Empty:break
            self.pending.pop(tag,None)
            self.photos[tag]=ImageTk.PhotoImage(image,master=self.a.root) if image else None
            if image:self.photo_pixels+=image.width*image.height
            if tag[0]=='card':dirty=True
            else:
                for row in getattr(self.a,'file_display_rows',[]):
                    if row.tag==tag:self.set_thumb(row)
        # Bound RGBA pixel storage as well as the entry count at large window sizes.
        if dirty and (len(self.photos)>480 or self.photo_pixels>12*1024*1024):
            for tag in list(self.photos):
                if len(self.photos)<=480 and self.photo_pixels<=12*1024*1024:break
                if tag in self.visible_thumbs:continue
                photo=self.photos.pop(tag)
                if photo:self.photo_pixels-=photo.width()*photo.height()
        if dirty and self.card:self.schedule()
        self.a.root.after(70,self.flush)

    def set_thumb(self,row):
        photo=self.photos.get(row.tag)
        row.photo=photo
        row.thumb.configure(image=photo or '',text='' if photo else '—' if row.tag in self.photos else '…')

    def replace_leader(self,index,path=None):
        a=self.a
        if a.busy or self.card or index>=len(a.items):return
        item=dict(a.items[index])
        if not path:
            path=filedialog.askopenfilename(parent=a.root,title='리더 이미지 교체',filetypes=[('이미지','*.png *.webp *.dds *.jpg *.jpeg *.bmp')])
        if not path:return
        def done(size):
            if item.get('kind')!='dds':a.start_checks()
            a.render_files()
            a.status.set(f'교체 대기 · {size[0]}×{size[1]} · 적용 버튼을 누르면 반영됩니다.')
        a.run(lambda:leader_override.replace(item,path),done)
    def drop_leader(self,index,event):
        paths=self.a.root.tk.splitlist(event.data)
        if len(paths)!=1 or self.a.busy or self.card or index>=len(self.a.items):
            self.a.status.set('한 행에 이미지 한 장씩 놓으세요.')
            return 'refuse_drop'
        self.replace_leader(index,paths[0])
        return 'copy'
    def leader_row(self,row,index,item):
        if not hasattr(row,'thumb'):
            box=tk.Frame(row,bg=BG,width=1,height=43);box.grid(row=0,column=3,sticky='nsew')
            box.pack_propagate(False)
            row.replace_button=ttk.Button(box,style='Mini.TButton',width=5,text='교체',command=lambda:self.replace_leader(index))
            row.preview_button=ttk.Button(box,style='Mini.TButton',width=8,text='크게보기',command=lambda:self.a.preview(index))
            for button in (row.replace_button,row.preview_button):button.pack(side='right',padx=2)
            needed=sum(b.winfo_reqwidth() for b in (row.replace_button,row.preview_button))+72
            if needed>self.a.action_width():
                self.a.actions_min=needed
                self.a.layout_columns(self.a.file_rows.winfo_width())
            row.thumb=tk.Label(box,bg=BG,cursor='hand2',padx=0,pady=0,bd=0)
            row.thumb.pack(side='left',expand=True,fill='both')
            for widget in (row.thumb,*row.labels):
                widget.bind('<Button-1>',lambda e:self.select(index,e))
                widget.bind('<Double-Button-1>',lambda e:self.a.preview(index))
            if self.dnd:
                for widget in (row,box,row.thumb,*row.labels,row.replace_button,row.preview_button):
                    widget.drop_target_register(DND_FILES)
                    widget.dnd_bind('<<Drop>>',lambda e:self.drop_leader(index,e))
        row.tag=('leader',item['source'],item.get('source_sha'),leader_override.revision(item))
        self.set_thumb(row)
        self.thumb(row.tag,lambda i=dict(item):next(cm.leader_images(i))[1],(60,39))
        self.highlight(row,index)

    def highlight(self,row,i):
        color='#384c68' if i in self.selection else BG
        for widget in (row,row.thumb,*row.labels):widget.configure(bg=color)

    def track_leaders(self):
        key=tuple(i['source'] for i in self.a.items)
        if key!=self.leader_key:
            for tag,future in list(self.pending.items()):
                if tag[0]=='leader' and tag[1] not in key and future.cancel():del self.pending[tag]
            self.leader_key=key
            self.selection.clear()
            self.update_count()

    def update_count(self):
        self.bulk_count()
        self.count.configure(text=f'{len(self.selection):,}개 선택')
        if self.card:self.controls()
        else:
            for i,row in enumerate(getattr(self.a,'file_display_rows',[])):self.highlight(row,i)

    def select(self,key,event):
        if self.a.busy:return
        if self.card:self.cv.focus_set()
        else:self.detail_focus=True;self.a.root.focus_set()
        if event.state&4:self.selection.symmetric_difference_update({key})
        else:self.selection={key}
        self.update_count()
        if self.card:self.schedule()

    def open_one(self):
        if not self.card and len(self.a.picked)==1:self.a.open_studio(self.a.picked[0])

    def style_studio(self,hover):
        self.studio_hover=hover
        enabled=len(self.a.picked)==1 and (not self.a.busy or self.a.discovering)
        color='#ffe092' if hover else YELLOW
        self.studio.configure(state='normal' if enabled else 'disabled',bg=color if enabled else '#514933',
                              cursor='hand2' if enabled else '')

    def bulk_count(self):
        if self.card:
            self.studio.pack_forget()
            n=len({k for k,b in self.selection})
            self.bulk_label.configure(text=f'카드 이미지 {n:,}개 선택  ·  Ctrl + 클릭으로 복수 선택',wraplength=0)
            return
        if not self.studio.winfo_manager():self.studio.pack(side='left',before=self.bulk_label,padx=(14,9))
        self.style_studio(self.studio_hover)
        width=self.bulk_label.master.winfo_width()
        text=f'리더 {len(self.a.picked)}명 선택'
        if width>=1020:text+='  ·  Ctrl + 클릭으로 복수 선택'
        if width>=810:text+='  ·  더블클릭으로 작업실 열기'
        elif width>=725:text+='\n더블클릭으로 작업실 열기'
        else:text+='\n더블클릭으로 열기'
        self.bulk_label.configure(text=text,wraplength=max(130,width-560))

    def bulk_all(self):
        if self.a.busy:return
        if self.card:
            self.cv.focus_set()
            return self.select_all(None)
        ids=[c['id'] for c in self.a.visible_leaders() if self.a.variants(c['id'])]
        last=self.a.selected
        if last in ids:ids.remove(last);ids.append(last)
        self.a.choose_leaders(ids)

    def bulk_clear(self):
        if self.card:return self.clear()
        self.a.choose_leaders([])

    def bulk_enabled(self,enabled):
        a=self.a
        if a.busy:return
        if self.card:
            if not self.lib:return
            keys={k for k,_ in self.selection if k in self.lib.slots and
                  (self.lib.slots[k].skin or (not enabled and self.lib.slots[k].applied))}
            if keys:
                try:self.lib.set_enabled(keys,enabled)
                except OSError as exc:a.status.set('카드 설정 저장 실패 · '+str(exc));return
                self.schedule()
            target=f'카드 스킨 {len(keys):,}개'
        else:
            self.detail_focus=False
            keys={lid for lid in a.picked if a.variants(lid)}
            if keys:
                if enabled:a.disabled.difference_update(keys)
                else:a.disabled.update(keys)
                a.save_prefs();self.bulk_count();a.refresh_icon_styles();a.refresh_selection()
            target=f'리더 {len(keys)}명'
        if not keys:a.status.set('보유한 스킨을 먼저 선택하세요.');return
        action='켜기' if enabled else '끄기'
        button='선택만 적용' if self.card else '선택한 모드 수동 적용'
        a.status.set(f'{target} {action} 선택 · 게임을 종료하고 [{button}]을 누르세요.')

    def clear(self,event=None):
        if event and not self.card and not self.detail_focus:
            self.bulk_clear();return 'break'
        if self.a.busy:return
        self.selection.clear()
        self.update_count()
        if self.card:self.schedule()
        return 'break'

    def select_all(self,event):
        if self.a.busy or (event and self.card and event.widget==self.entry):return
        if not self.card and not self.detail_focus:
            self.bulk_all();return 'break'
        if self.card:
            self.selection={(k,b) for _,_,pair in self.results or [] for k in pair if k in self.lib.slots for b in (False,True) if not b or self.lib.slots[k].skin}
            self.schedule()
        else:self.selection=set(range(len(self.a.items)))
        self.update_count()
        return 'break'

    def hit(self,x,y):
        y=self.cv.canvasy(y)
        return next((v for (l,t,r,b),v in self.cells.items() if l<=x<=r and t<=y<=b),None)

    def click(self,e):
        cell=self.hit(e.x,e.y)
        if cell:self.select(cell[:2],e)

    def toggle(self,e):
        if self.a.busy:return
        cell=self.hit(e.x,e.y)
        if not cell or not cell[1]:return
        k=cell[0];slot=self.lib.slots[k]
        if not slot.skin and not slot.applied:return
        if (k,True) in self.selection:
            self.bulk_enabled(k in self.lib.off);return
        try:self.lib.toggle(k)
        except OSError as exc:self.a.status.set('카드 설정 저장 실패 · '+str(exc));return
        if (k,True) not in self.selection:self.select((k,True),e)
        self.schedule()
        self.a.status.set(cell[2]+(' · 비활성화 선택 · 적용하면 원본으로 복원합니다.' if k in self.lib.off else ' · 활성화 선택 · 적용하면 스킨으로 교체합니다.'))

    def enlarge(self,e):
        cell=self.hit(e.x,e.y)
        if not cell or self.a.busy:return
        k,b,name=cell;slot=self.lib.slots[k]
        if b and not slot.skin:
            if not self.mode:self.choose(k)
            return
        title=name+' · '+('진화 후' if int(k.split('_')[0])%2 else '진화 전')+(' 스킨' if b else ' 원본')
        self.a.show_preview_item({'stable_name':title,'card':(slot,b)},title)

    def choose(self,k=None):
        if self.a.busy:return
        if k is None and len(self.selection)==1:
            k,b=next(iter(self.selection))
            if not b:k=None
        if self.mode or not k:
            self.a.status.set('자세히 보기에서 교체할 스킨 칸 한 개를 선택하세요.');return
        path=filedialog.askopenfilename(parent=self.a.root,filetypes=[('카드 이미지','*.dds *.png *.jpg *.jpeg *.webp *.bmp')])
        if path:self.custom(k,path)

    def drop(self,e):
        paths=self.cv.tk.splitlist(e.data)
        cell=self.hit(e.x_root-self.cv.winfo_rootx(),e.y_root-self.cv.winfo_rooty())
        if self.mode or not cell or not cell[1] or len(paths)!=1 or self.a.busy:
            self.a.status.set('자세히 보기의 스킨 칸에 한 번에 이미지 하나를 놓으세요.');return 'refuse_drop'
        self.custom(cell[0],paths[0])
        return 'copy'

    def custom(self,k,path):
        try:self.lib.drop(k,path)
        except Exception as exc:messagebox.showerror('이미지 지정 오류',str(exc),parent=self.a.root);return
        self.selection={(k,True)}
        self.generation+=1
        self.update_count()
        self.schedule()
        self.a.status.set('커스텀 스킨을 저장했습니다. [변경 적용] 또는 [선택만 적용]을 누르면 게임에 반영됩니다.')

    def pick(self):
        path=filedialog.askdirectory(parent=self.a.root,initialdir=self.out or str(self.a.app_dir))
        if path:
            self.out=path;self.a.save_prefs()
            self.a.status.set('추출 폴더 · '+path)

    def extract(self,fmt):
        if self.a.busy or (self.card and not self.lib):return
        if self.card:
            entries=[(name,self.lib.slots[k],b) for name,_,pair in self.results or [] for k in pair for b in (False,True)
                     if (k,b) in self.selection and (not b or self.lib.slots[k].skin)]
        else:entries=[self.a.items[i] for i in sorted(self.selection)]
        if not entries:self.a.status.set('추출할 이미지를 먼저 선택하세요.');return
        if not self.out:self.pick()
        if not self.out:return
        out=self.out
        self.a.run(lambda:cm.export(out,entries,fmt,self.a.log),lambda r:self.a.status.set(f'추출 완료 · {r[0]}개 · 이미지 없는 항목 {r[1]}개 · {out}'))

    def apply(self,all_cards=False,restore=False,*,changes=False):
        if self.a.busy:return
        selected=None if all_cards or changes else {k for k,b in self.selection}
        if selected==set():self.a.status.set('카드 이미지를 먼저 선택하세요.');return
        def confirm():
            lib=self.lib
            keys=lib.changed_keys() if changes else selected
            targets=lib.targets(keys,restore)
            if not targets:
                self.a.status.set('적용할 직접 변경 사항이 없습니다.' if changes else '적용 또는 복원할 카드가 없습니다.')
                return
            back=sum(restore or s.key in lib.off for s in targets)
            if changes:note='직접 이미지를 지정하거나 켜고 끈 카드만 적용합니다. 검색 범위와 무관합니다.'
            elif all_cards and restore:note='WB Swap으로 직접 패치한 모든 카드를 원본으로 복원합니다. 검색 범위와 무관합니다.'
            elif all_cards:note='검색과 관계없이 전체 카드'
            else:note='선택한 카드의 해당 진화 단계'
            note+=f'\n스킨 적용 대상 {len(targets)-back}개 · 원본 복원 대상 {back}개\n{lib.cat.dat}\n\n변경 전 파일을 백업합니다.'
            if lib.errors and all_cards:note+=f'\n원본 확인이 필요한 {len(lib.errors)}개는 제외합니다.'
            if any(s.filename.casefold() in lib.connected for s in targets):note+='\nSpecial K에 같은 DDS가 있습니다. 결과는 Special K를 끄고 확인하세요.'
            if keys is not None and len(targets)<len(keys):note+=f'\n선택한 단계 중 대상이 없는 {len(keys)-len(targets)}개는 제외합니다.'
            if not messagebox.askokcancel('카드 직접 패치',note,parent=self.a.root):return
            def done(r):
                if r[0]:self.a.mark_applied();self.a.save_prefs()
                self.schedule()
                warning=' · 일부 기록 저장 실패 (로그 확인)' if lib.index.warnings else ''
                self.a.patch_complete(f'카드 패치 완료 · 교체 {r[0]-r[1]}개 · 원본 복원 {r[1]}개 · 변경 없음 {len(targets)-r[0]}개 (빠른 건너뛰기 {lib.skipped}개)'+warning)
            self.a.run(lambda:lib.apply(targets,restore,self.a.log),done)
        # Direct edits are already in this library. apply() checks the catalog,
        # target and source again before writing. Discovery still rescans all DDS.
        self.sync(not changes,confirm)
