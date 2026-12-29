"""WB Swap mode switch, shared selection/export, virtual card comparison grid."""
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import queue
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
        self.selection=set()
        self.leader_key=()
        self.out=prefs.get('extract_directory','')
        self.mode=0
        self.results=None
        self.photos=OrderedDict()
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
        self.footer=ttk.Frame(middle)
        self.footer.pack(side='bottom',fill='x',pady=(8,0))
        ttk.Style().configure('Mini.TButton',font=(FONT,10),padding=(6,5))
        self.folder=self.btn(self.footer,'추출 폴더 선택',self.pick)
        self.count=ttk.Label(self.footer,font=(FONT,10),foreground=GREEN)
        self.count.pack(side='left',padx=6)
        self.btn(self.footer,'선택 해제',self.clear)
        self.btn(self.footer,'JPG로',lambda:self.extract('jpg'),'right')
        self.btn(self.footer,'원본 DDS로',lambda:self.extract('dds'),'right')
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
        a.canvas.itemconfigure(a.window,height=max(760 if card else 1180,a.canvas.winfo_height()))
        a.canvas.yview_moveto(0)
        self.head()
        self.update_count()
        if card:
            self.leader_paths=(a.dat.get(),a.mod.get(),a.sk.get())
            self.leaders.pack_forget()
            self.cards.pack(fill='both',expand=True)
            self.entry.focus_set()
            self.controls()
            self.schedule()
            self.sync()
        else:
            self.cards.pack_forget()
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
            '클릭        이미지 또는 상세정보 행 선택\nCtrl + 클릭        복수 선택 / 개별 해제\nCtrl + A        현재 목록 전체 선택\nCtrl + D  /  Esc        선택 해제\n'
            '더블클릭        카드 또는 리더 썸네일 크게보기\nEsc        크게보기 닫기\n우클릭        캐릭터 또는 카드 스킨 활성 전환\n\n'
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
        self.a.apply_button.configure(text='선택한 카드 적용',state='normal' if self.lib and self.selection and not self.a.busy else 'disabled')
        self.a.restore_button.configure(text='선택한 카드 원본 복원')

    def sync(self,force=False,then=None):
        a=self.a
        if a.busy:return
        state=(a.dat.get(),a.backup.get(),a.mod.get(),a.sk.get())
        if self.lib and self.state==state and not force:
            if then:then()
            else:self.report()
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
            cat=core.Catalog.scan(state[0],a.log)
            return cm.Library(cat,core.HOME/'cards',state[1],state[2],state[3],a.log)
        def done(lib):
            self.lib=lib
            packs=[cm.ALL]+list(dict.fromkeys(r[1] for r in lib.groups))
            self.pack['values']=packs
            if self.pack.get() not in packs:self.pack.set(cm.ALL)
            self.generation+=1
            self.selection={k for k in self.selection if k[0] in lib.slots and (not k[1] or lib.slots[k[0]].skin)}
            self.update_count()
            self.report()
            if getattr(self,'searched',False):self.filter()
            if then:then()
        a.run(worker,done)

    def report(self):
        lib=self.lib
        count=sum(bool(s.skin) for s in lib.slots.values())
        on=sum(s.applied for s in lib.slots.values())
        self.a.status.set(f'카드 이미지 {len(lib.slots):,}개 · 보유 {count:,}개 · 직접 적용 {on:,}개 · 확인 필요 {len(lib.errors)}개   |   카드명 또는 확장팩명으로 검색하세요.')

    def search(self,event=None):
        if self.a.busy and self.lib:return
        self.searched=True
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
            cv.configure(scrollregion=(0,0,w,h))
            for y in range(1,h,105):cv.create_line(0,y,w,y,fill='#283342')
            text='검색하면 카드 목록이 나옵니다.\n입력 없이 검색창에 엔터를 치면 전체 목록이 나옵니다.' if self.results is None else '검색 결과가 없습니다.'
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
                        self.thumb(tag,lambda s=slot,b=skin:cm.card_image(s,b),side-5)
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

    def thumb(self,tag,get,size):
        if tag in self.photos:
            self.photos.move_to_end(tag)
            return
        if tag in self.pending:return
        def task():
            try:
                image=get()
                image.thumbnail((size,size),Image.Resampling.BILINEAR)
            except Exception:image=None
            self.queue.put((tag,image))
        self.pending[tag]=self.pool.submit(task)

    def prune(self):
        visible={('card',self.generation,k,b,r[2]-r[0]) for r,(k,b,_) in self.cells.items()}
        for tag,future in list(self.pending.items()):
            if tag[0]=='card' and tag not in visible and future.cancel():del self.pending[tag]

    def flush(self):
        dirty=False
        for _ in range(50):
            try:tag,image=self.queue.get_nowait()
            except queue.Empty:break
            self.pending.pop(tag,None)
            self.photos[tag]=ImageTk.PhotoImage(image,master=self.a.root) if image else None
            if tag[0]=='card':dirty=True
            else:
                for row in getattr(self.a,'file_display_rows',[]):
                    if row.tag==tag:self.set_thumb(row)
        while len(self.photos)>480:self.photos.popitem(last=False)
        if dirty and self.card:self.schedule()
        self.a.root.after(70,self.flush)

    def set_thumb(self,row):
        photo=self.photos.get(row.tag)
        row.photo=photo
        row.thumb.configure(image=photo or '',text='' if photo else '—' if row.tag in self.photos else '…')

    def leader_row(self,row,index,item):
        if not hasattr(row,'thumb'):
            box=tk.Frame(row,bg=BG);box.grid(row=0,column=3,sticky='nsew')
            row.preview_button=ttk.Button(box,style='Mini.TButton',width=7,text='크게보기',command=lambda:self.a.preview(index))
            row.preview_button.pack(side='right',padx=1)
            row.thumb=tk.Label(box,bg=BG,cursor='hand2')
            row.thumb.pack(side='left',expand=True,fill='both')
            for widget in (row.thumb,*row.labels):
                widget.bind('<Button-1>',lambda e:self.select(index,e))
                widget.bind('<Double-Button-1>',lambda e:self.a.preview(index))
        row.tag=('leader',item['source'],item.get('source_sha'))
        self.set_thumb(row)
        if Path(item['source']).is_file():
            self.thumb(row.tag,lambda i=dict(item):next(cm.leader_images(i))[1],39)
        self.highlight(row,index)

    def highlight(self,row,i):
        color='#384c68' if i in self.selection else BG
        for widget in (row,row.thumb,*row.labels):widget.configure(bg=color)

    def track_leaders(self):
        key=tuple(i['source'] for i in self.a.items)
        if key!=self.leader_key:
            self.leader_key=key
            self.selection.clear()
            self.update_count()

    def update_count(self):
        self.count.configure(text=f'{len(self.selection):,}개 선택')
        if self.card:self.controls()
        else:
            for i,row in enumerate(getattr(self.a,'file_display_rows',[])):self.highlight(row,i)

    def select(self,key,event):
        if self.a.busy:return
        if self.card:self.cv.focus_set()
        else:self.a.root.focus_set()
        if event.state&4:self.selection.symmetric_difference_update({key})
        else:self.selection={key}
        self.update_count()
        if self.card:self.schedule()

    def clear(self,event=None):
        if self.a.busy:return
        self.selection.clear()
        self.update_count()
        if self.card:self.schedule()
        return 'break'

    def select_all(self,event):
        if event.widget==self.entry or self.a.busy:return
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
        self.lib.toggle(k)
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
        self.a.status.set('커스텀 스킨을 저장했습니다. 선택한 카드 적용을 누르면 게임에 반영됩니다.')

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

    def apply(self,all_cards=False,restore=False):
        if self.a.busy:return
        keys=None if all_cards else {k for k,b in self.selection}
        if keys==set():self.a.status.set('카드 이미지를 먼저 선택하세요.');return
        def confirm():
            lib=self.lib
            targets=lib.targets(keys,restore)
            if not targets:
                self.a.status.set('적용 또는 복원할 카드가 없습니다.');return
            back=sum(restore or s.key in lib.off for s in targets)
            note='검색과 관계없이 전체 카드' if all_cards else '선택한 카드의 해당 진화 단계'
            note+=f'\n스킨 적용 대상 {len(targets)-back}개 · 원본 복원 대상 {back}개\n{lib.cat.dat}\n\n변경 전 파일을 백업합니다.'
            if lib.errors:note+=f'\n원본 확인이 필요한 {len(lib.errors)}개는 제외합니다.'
            if any(s.filename.casefold() in lib.connected for s in targets):note+='\nSpecial K에 같은 DDS가 있습니다. 결과는 Special K를 끄고 확인하세요.'
            if keys is not None and len(targets)<len(keys):note+=f'\n선택한 단계 중 대상이 없는 {len(keys)-len(targets)}개는 제외합니다.'
            if not messagebox.askokcancel('카드 직접 패치',note,parent=self.a.root):return
            def done(r):
                if r[0]:self.a.mark_applied();self.a.save_prefs()
                self.schedule()
                warning=' · 일부 기록 저장 실패 (로그 확인)' if lib.index.warnings else ''
                self.a.patch_complete(f'카드 패치 완료 · 교체 {r[0]-r[1]}개 · 원본 복원 {r[1]}개 · 변경 없음 {len(targets)-r[0]}개 (빠른 건너뛰기 {lib.skipped}개)'+warning)
            self.a.run(lambda:lib.apply(targets,restore,self.a.log),done)
        self.sync(True,confirm)
