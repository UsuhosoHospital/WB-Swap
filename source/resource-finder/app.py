import sys,os,json,threading,queue,traceback,time,uuid,subprocess
from pathlib import Path
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
import core  # Adds the bundled dependencies to the source launcher path.
from PIL import Image,ImageTk,ImageOps,ImageDraw,ImageFont,ImageFilter,ImageChops
import leader_ui,updates,webbrowser
import wb_workflow as workflow
import specialk_mods, sk_picker, mod_backup
import studio_launch
from tkinter import font as tkfont
INSTALL_GUIDE='상위 설치 폴더·게임 폴더·dat 폴더\n어디를 선택해도 자동으로 찾습니다.'
BG='#191f29';PANEL='#222c3a';FG='#eaf0fa';MUTED='#a0afc4';BLUE='#78acff';YELLOW='#ffd46c'
import card_dds
import card_view, card_mode, leader_cache
from wb_version import VERSION

def read_studio_updates(mod,catalog,base,seen,library):
    changes,errors=core.studio_changes(catalog,mod,seen,library)
    checks={}
    if catalog is not None:
        pending=[i for change in changes.values() for i in change.rows or () if leader_cache.eligible(i)]
        if pending:
            catalog.ensure_current()
            for item in pending:
                key=leader_cache.identity(item)
                try:checks[key]=core.prepare(catalog,dict(item),base,None)
                except Exception as exc:checks[key]=dict(status='확인 필요',error=str(exc))
            catalog.ensure_current()
    return changes,checks,errors

def _slot_error(variants,index):
    if type(index) is int and 0<=index<len(variants):
        return variants[index].get('error','')
    return ''

def _can_inspect(variants,index):
    return workflow.available_slot(variants,index) or bool(_slot_error(variants,index))

class Tooltip:
    def __init__(self,widget,text):
        self.widget=widget;self.text=text;self.timer=None;self.tip=None
        widget.bind('<Enter>',self.enter,add='+');widget.bind('<Leave>',self.hide,add='+');widget.bind('<ButtonPress>',self.hide,add='+')
    def enter(self,event=None):self.timer=self.widget.after(450,self.show)
    def show(self):
        self.timer=None
        if not self.widget.winfo_exists():return
        self.tip=tk.Toplevel(self.widget);self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f'+{self.widget.winfo_rootx()+8}+{self.widget.winfo_rooty()+self.widget.winfo_height()+6}')
        tk.Label(self.tip,text=self.text(),bg='#101722',fg=FG,font=('맑은 고딕',10),padx=10,pady=7,justify='left').pack()
    def hide(self,event=None):
        if self.timer:self.widget.after_cancel(self.timer);self.timer=None
        if self.tip:self.tip.destroy();self.tip=None

class App:
    def __init__(self,root,auto=True,test=False,preferences_path=None):
        self.root=root;self.test=test;root.title('WB Swap v'+VERSION);root.configure(bg=BG)
        self.studio_loading=None
        self.app_dir=core.APP_DIR
        self.prefs_path=Path(preferences_path) if preferences_path else self.app_dir/'settings/preferences.json'
        prefs={}
        if (not test or preferences_path) and self.prefs_path.exists():
            try:prefs=json.loads(self.prefs_path.read_text(encoding='utf-8'))
            except (OSError,ValueError):pass
        if not isinstance(prefs,dict):prefs={}
        folder,dat,self.auto_game_installation=workflow.startup_installation(prefs,auto=auto)
        if auto and not test:prefs=workflow.load_preferences(dat,prefs,self.prefs_path)
        self.geometry=prefs.get('window_geometry','1600x1220')
        try:root.geometry(self.geometry)
        except tk.TclError:root.geometry('1600x1220')
        root.minsize(1280,760)
        self.font_loaded=False
        try:
            import ctypes
            self.font_loaded=bool(ctypes.windll.gdi32.AddFontResourceExW(str(leader_ui.ASSETS/'fonts/Jua-Regular.ttf'),0x10,0))
            self.app_icon=ImageTk.PhotoImage(Image.open(leader_ui.ASSETS/'app-icon.png'));root.iconphoto(True,self.app_icon)
            if sys.platform=='win32':root.iconbitmap(str(leader_ui.ASSETS/'app-icon.ico'))
        except Exception:pass
        self.jobs=queue.Queue();self.busy=False;self.catalog=None;self.base=None;self.library=[];self.selected='1007';self.picked=[];self.plans=[];self.items=[];self.active_slot=0;self.preview_photos=[]
        self.checks={}
        self.discovering=False
        self.check_task=None
        self.variant_source=None
        self.studio_seen={};self.studio_pending=None;self.studio_due=0
        self.new_release=None;self.character_canvases={};self.update_badge=None;self.update_checked=False;self.character_origins={}
        self.character_sources={};self.character_normal_photos={};self.left_glow_photo=None
        self.leaders=leader_ui.load_leaders();self.byid={c['id']:c for c in self.leaders}
        self.disabled=set(prefs.get('disabled',[]));self.sessions=prefs.get('sessions',{});self.slot_folders=prefs.get('leader_mod_folders',{});self.selected_slots=prefs.get('selected_mod_slots',{})
        self.preview_position=prefs.get('preview_position','');self.roster_offset=int(prefs.get('roster_split_offset',0))
        self.hide_male=tk.BooleanVar(value=prefs.get('hide_male_animals',True));self.hide_unowned=tk.BooleanVar(value=not prefs.get('show_unowned',False))
        self.show_unowned=tk.BooleanVar(value=prefs.get('show_unowned',False));self.temp_color=tk.BooleanVar(value=prefs.get('color_unowned',False))
        stored_sk=specialk_mods.saved_texture_root(prefs.get('special_k_directory',''))
        self.sk=tk.StringVar(value=str(stored_sk) if stored_sk else '')
        if auto and not prefs.get('mod_bundle_directory'):
            prefs['mod_bundle_directory']=workflow.saved_bundle(dat)
        self.steam=tk.StringVar(value=folder);self.mod=tk.StringVar(value=prefs.get('mod_bundle_directory',''));self.backup=tk.StringVar(value=str(self.app_dir/str(prefs.get('backup_directory','data/backups'))))
        self.dat=tk.StringVar(value=str(dat));self.status=tk.StringVar(value='디렉토리를 설정한 뒤 패치 자동 검색·적용을 눌러주세요.');self.summary=tk.StringVar(value='리더 스킨 상세정보');self.counts=tk.StringVar();self.slot_note=tk.StringVar()
        style=ttk.Style(root);style.theme_use('clam')
        style.configure('TFrame',background=BG);style.configure('TLabel',background=BG,foreground=FG,font=('맑은 고딕',12));style.configure('TButton',font=('맑은 고딕',12),padding=(6,8),background=PANEL,foreground=FG,bordercolor='#344055',lightcolor='#344055',darkcolor='#344055')
        style.map('TButton',background=[('disabled','#242d38'),('active','#344255')],foreground=[('disabled','#748296'),('active',FG)])
        style.configure('TSeparator',background='#344055');style.configure('Vertical.TScrollbar',background=PANEL,troughcolor=BG,arrowcolor=MUTED,bordercolor=BG)
        style.configure('TCheckbutton',background=BG,foreground=FG,font=('맑은 고딕',12));style.map('TCheckbutton',background=[('active',PANEL)],foreground=[('active',FG)])
        style.configure('Primary.TButton',background='#6599df',foreground='white',font=('맑은 고딕',12,'bold'));style.map('Primary.TButton',background=[('active','#7aa9eb'),('disabled','#354d70')])
        self.switch_images=[]
        for color,x in [('#344052',2),('#699cdc',14)]:
            image=Image.new('RGBA',(29,17));draw=ImageDraw.Draw(image);draw.rounded_rectangle((0,0,28,16),radius=8,fill=color);draw.ellipse((x,2,x+12,14),fill='#eef5ff');self.switch_images.append(ImageTk.PhotoImage(image))
        if 'WBSwitch.indicator' not in style.element_names():style.element_create('WBSwitch.indicator','image',self.switch_images[0],('selected',self.switch_images[1]))
        style.layout('WBSwitch.TCheckbutton',[('Checkbutton.padding',{'sticky':'nswe','children':[('WBSwitch.indicator',{'side':'right','sticky':'e'}),('Checkbutton.label',{'side':'left','sticky':'w'})]})])
        style.configure('WBSwitch.TCheckbutton',background=BG,foreground=FG,font=('맑은 고딕',12),padding=(0,5))
        style.map('WBSwitch.TCheckbutton',background=[('active',BG)])
        style.configure('Slot.TButton',padding=(3,4));style.configure('Selected.Slot.TButton',background=BLUE,foreground='#122540')
        self.canvas=tk.Canvas(root,bg=BG,highlightthickness=0);scroll=ttk.Scrollbar(root,orient='vertical',command=self.canvas.yview);self.canvas.configure(yscrollcommand=scroll.set);scroll.pack(side='right',fill='y');self.canvas.pack(side='left',fill='both',expand=True)
        self.outer=ttk.Frame(self.canvas,padding=(0,0));self.window=self.canvas.create_window((0,0),window=self.outer,anchor='nw')
        self.canvas.bind('<Configure>',lambda e:(self.canvas.itemconfigure(self.window,width=e.width,height=max(760 if self.work.card else 1180,e.height))))
        self.outer.bind('<Configure>',lambda e:self.canvas.configure(scrollregion=self.canvas.bbox('all')));root.bind_all('<MouseWheel>',self.wheel)
        self.outer.columnconfigure(0,minsize=284);self.outer.columnconfigure(1,weight=1);self.outer.columnconfigure(2,minsize=284);self.outer.rowconfigure(0,weight=1)
        left_column=ttk.Frame(self.outer,padding=(0,20,0,0));left_column.grid(row=0,column=0,sticky='nsew');left_column.pack_propagate(False);left_column.configure(width=284)
        left=ttk.Frame(left_column,padding=(18,0,18,0));left.pack(fill='x')
        middle=ttk.Frame(self.outer,padding=(18,22,18,12));middle.grid(row=0,column=1,sticky='nsew')
        right=ttk.Frame(self.outer,padding=(18,23,18,0));right.grid(row=0,column=2,sticky='nsew');right.pack_propagate(False);right.configure(width=284)
        brand=ttk.Frame(left);brand.pack(fill='x')
        with Image.open(leader_ui.ASSETS/'app-icon.png') as icon:self.brand_icon=ImageTk.PhotoImage(icon.convert('RGBA').resize((36,36),Image.Resampling.LANCZOS))
        ttk.Label(brand,image=self.brand_icon).pack(side='left',padx=(0,7));ttk.Label(brand,text='WB Swap',font=('맑은 고딕',22,'bold')).pack(side='left');ttk.Label(brand,text='v'+VERSION,foreground=MUTED,font=('맑은 고딕',10)).pack(side='left',padx=5)
        ttk.Label(left,text='패치가 바뀌어도 내부 리소스 이름을 확인해 자동으로 연결시켜줍니다! 연결이 끊긴 잉여 파일도 지워줍니다.',foreground=MUTED,wraplength=245,font=('맑은 고딕',10)).pack(anchor='w',pady=(12,20))
        self.directory_buttons=[]
        for key,label,var in [('steam','스팀/에픽 설치 폴더',self.steam),('mod','모드 번들 폴더',self.mod)]:
            ttk.Label(left,text=label,foreground=MUTED,font=('맑은 고딕',10)).pack(anchor='w',pady=(0,5))
            line=ttk.Frame(left);line.pack(fill='x');line.columnconfigure(0,weight=1);line.columnconfigure(1,minsize=55)
            button=tk.Button(line,text='디렉토리 설정 필요',width=1,command=lambda k=key:self.pick_directory(k),bg='#a02d43',activebackground='#b63b53',fg='white',activeforeground='white',font=('Jua',-21),relief='flat',bd=0,padx=2,pady=6,cursor='hand2');button.grid(row=0,column=0,sticky='ew',padx=(0,7))
            button.hint=ttk.Label(line,text='←클릭!',font=('Jua',-18));button.hint.grid(row=0,column=1,sticky='e')
            button.pathlabel=ttk.Label(left,foreground=MUTED,font=('맑은 고딕',10),wraplength=245);button.pathlabel.pack(anchor='w',pady=(3,17 if key=='steam' else 0))
            self.directory_buttons.append((key,button,var));Tooltip(button,lambda v=var:v.get() or '폴더를 선택해주세요.')
        self.scan_font=tkfont.Font(family='Jua',size=-31)
        while self.scan_font.measure('패치 자동 검색·적용')>246:self.scan_font.configure(size=self.scan_font.cget('size')+1)
        self.scan_button=tk.Button(left,text='패치 자동 검색·적용',command=self.scan,bg='#a02d43',activebackground='#b63b53',fg='white',activeforeground='white',font=self.scan_font,relief='flat',bd=0,padx=1,pady=5,cursor='hand2');self.scan_button.pack(fill='x',pady=(18,0),ipady=4)
        self.last_applied=tk.StringVar(value=prefs.get('last_applied','—'))
        self.date_label=ttk.Label(left,foreground=YELLOW,font=('맑은 고딕',10))
        self.date_label.pack(anchor='w',pady=(6,0))
        self.date_label.configure(text='최종 모드 적용일 : '+self.last_applied.get())
        style.configure('Backup.Mini.TButton',background='#248558',foreground='white')
        style.map('Backup.Mini.TButton',background=[('disabled','#29493e'),('active','#309a68')])
        backup_row=ttk.Frame(left)
        backup_row.pack(fill='x',pady=(7,0))
        backup_row.columnconfigure((0,1),weight=1,uniform='backup')
        self.backup_all_button=ttk.Button(backup_row,text='모든 모드 백업',style='Backup.Mini.TButton',
                                          width=10,command=self.backup_all_mods)
        self.backup_all_button.grid(row=0,column=0,sticky='ew',padx=(0,4))
        Tooltip(self.backup_all_button,lambda:'번들, Special K, 커스텀 이미지와 작업실 저장본을 ZIP으로 보관합니다.\n'+
                str(Path(self.backup.get())/mod_backup.FOLDER))
        self.character_photos=[]
        self.add_character(left_column,'lumiore-user-selected.png',False)
        self.work=card_view.Workspace(self,middle,prefs)
        middle=self.work.leaders
        self.leader_split=tk.PanedWindow(middle,orient='vertical',bg='#344055',sashwidth=7,sashrelief='raised',showhandle=True,handlepad=12,handlesize=8,opaqueresize=True,bd=0)
        self.leader_split.pack(fill='both',expand=True)
        self.roster_view=ttk.Frame(self.leader_split);self.details_view=ttk.Frame(self.leader_split)
        self.leader_split.add(self.roster_view,minsize=100,stretch='never');self.leader_split.add(self.details_view,minsize=180,stretch='always')
        self.roster_canvas=tk.Canvas(self.roster_view,bg=BG,highlightthickness=0,height=570,yscrollincrement=24)
        self.roster_scroll=ttk.Scrollbar(self.roster_view,orient='vertical',command=self.roster_canvas.yview)
        self.roster_canvas.configure(yscrollcommand=self.roster_scroll.set);self.roster_canvas.pack(side='left',fill='both',expand=True)
        self.roster=ttk.Frame(self.roster_canvas);self.roster_window=self.roster_canvas.create_window((0,0),window=self.roster,anchor='nw')
        self.roster_content_height=None;self.roster_resize_job=None
        self.roster_canvas.bind('<Configure>',self.roster_view_changed);self.roster.bind('<Configure>',self.roster_content_changed)
        self.leader_split.bind('<ButtonRelease-1>',self.remember_roster_split)
        self.class_areas=[];self.icon_cells=[];self.row_pending=set();self.photos={}
        for c in self.leaders:
            with Image.open(leader_ui.ASSETS/'faces'/f'{c["id"]}.png') as image:
                image=image.convert('RGBA').resize((63,63),Image.Resampling.LANCZOS);gray=ImageOps.grayscale(image);muted=ImageOps.colorize(gray,'#253040','#7e8998').convert('RGBA');muted.putalpha(image.getchannel('A'));yellow=ImageOps.colorize(gray,'#403018','#ffe092').convert('RGBA');yellow.putalpha(image.getchannel('A'))
                self.photos[c['id']]={key:ImageTk.PhotoImage(img) for key,img in [('normal',image),('gray',muted),('yellow',yellow)]}
        summary=ttk.Frame(self.details_view);summary.pack(fill='x',pady=(12,10))
        ttk.Label(summary,textvariable=self.summary,font=('맑은 고딕',14,'bold')).pack(side='left')
        ttk.Label(summary,textvariable=self.counts,foreground=MUTED,font=('맑은 고딕',10)).pack(side='left',padx=10)
        self.missing_label=ttk.Label(summary,text='',foreground=YELLOW,font=('맑은 고딕',10,'bold'));self.missing_label.pack(side='left')
        self.slots=[]
        for i in reversed(range(5)):
            button=ttk.Button(summary,text=str(i+1),width=2,style='Slot.TButton',command=lambda n=i:self.choose_slot(n),state='disabled');button.pack(side='right',padx=(3,0));self.slots.insert(0,button)
        ttk.Label(summary,text='모드 버전',foreground=MUTED,font=('맑은 고딕',10)).pack(side='right',padx=6)
        table=ttk.Frame(self.details_view);table.pack(fill='both',expand=True);self.file_canvas=tk.Canvas(table,height=300,bg='#161d28',highlightthickness=0);file_scroll=ttk.Scrollbar(table,orient='vertical',command=self.file_canvas.yview);self.file_canvas.configure(yscrollcommand=file_scroll.set);file_scroll.pack(side='right',fill='y');self.file_canvas.pack(side='left',fill='both',expand=True);self.file_rows=ttk.Frame(self.file_canvas);self.file_window=self.file_canvas.create_window((0,0),window=self.file_rows,anchor='nw');self.file_canvas.bind('<Configure>',lambda e:self.file_canvas.itemconfigure(self.file_window,width=e.width));self.file_rows.bind('<Configure>',lambda e:self.file_canvas.configure(scrollregion=self.file_canvas.bbox('all')))
        self.detail=tk.StringVar();ttk.Label(middle,textvariable=self.detail,foreground=MUTED,font=('맑은 고딕',12),wraplength=800).pack(anchor='w',pady=(8,5))
        self.logbox=tk.Text(middle,height=3,bg='#121823',fg=MUTED,relief='flat',font=('맑은 고딕',10),state='disabled');self.logbox.pack(fill='x',pady=(0,4))
        self.dds_notice=ttk.Label(middle,text=specialk_mods.NOTICE,foreground=YELLOW,font=('맑은 고딕',10),wraplength=900)
        self.resource_note=ttk.Label(middle,text='내부 리소스 이름으로 현재 패치의 교체 파일을 연결합니다.',foreground=MUTED,font=('맑은 고딕',10));self.resource_note.pack(anchor='w',pady=(0,3))
        ttk.Label(right,text='Special K 폴더 지정',font=('맑은 고딕',14,'bold')).pack(anchor='w',pady=(0,9))
        skrow=ttk.Frame(right);skrow.pack(fill='x');skrow.columnconfigure(0,weight=1);skrow.columnconfigure(1,weight=1)
        self.sk_search=tk.Button(skrow,text='폴더 자동 검색',command=self.search_sk,bg='#a02d43',fg='white',activebackground='#b63b53',activeforeground='white',font=('Jua',-20),relief='flat',bd=0,pady=6)
        self.sk_search.grid(row=0,column=0,sticky='ew',padx=(0,5));ttk.Button(skrow,text='폴더 변경',command=self.pick_sk).grid(row=0,column=1,sticky='ew')
        self.sk_label=ttk.Label(right,text='',foreground=MUTED,font=('맑은 고딕',9),wraplength=245);self.sk_label.pack(anchor='w',pady=(5,0));Tooltip(self.sk_label,lambda:self.sk.get())
        ttk.Label(right,text='Special K용 스킨도 번들 폴더에 넣어놓으면 인식해줍니다',foreground=MUTED,font=('맑은 고딕',10),wraplength=245).pack(anchor='w',pady=(5,8))
        ttk.Separator(right).pack(fill='x',pady=(0,8))
        ttk.Label(right,text='MOD 관리' ,font=('맑은 고딕',14,'bold')).pack(anchor='w',pady=(0,15))
        actions=ttk.Frame(right);actions.pack(fill='x')
        self.leader_actions=ttk.Frame(actions);self.leader_actions.pack(fill='x')
        self.apply_button=ttk.Button(self.leader_actions,text='선택한 모드 수동 적용',style='Primary.TButton',command=self.apply,state='disabled');self.apply_button.pack(fill='x',ipady=3)
        self.restore_button=ttk.Button(self.leader_actions,text='적용 전 파일 복원',command=self.restore);self.restore_button.pack(fill='x',pady=10,ipady=3)
        self.card_actions=ttk.Frame(actions)
        self.card_actions.columnconfigure((0,1),weight=1,uniform='card')
        self.card_buttons={}
        for i,(key,label,command,hint) in enumerate((
                ('changes','변경 적용',lambda:self.work.apply(changes=True),'이미지를 지정하거나 켜고 끈 카드만 적용합니다. 검색 범위와 무관합니다.'),
                ('selected','선택만 적용',lambda:self.work.apply(),'선택한 카드의 해당 진화 단계만 적용합니다.'),
                ('restore_all','전체 복원',lambda:self.work.apply(all_cards=True,restore=True),'WB Swap으로 직접 패치한 모든 카드를 게임 원본으로 복원합니다.'),
                ('restore_selected','선택만 복원',lambda:self.work.apply(restore=True),'선택한 카드의 해당 진화 단계만 게임 원본으로 복원합니다.'))):
            row,column=divmod(i,2)
            button=ttk.Button(self.card_actions,text=label,command=command,width=1,state='disabled',
                              style='TButton' if column else 'Primary.TButton')
            button.grid(row=row,column=column,sticky='ew',ipady=3,pady=10 if row else 0,
                        padx=(3,0) if column else (0,3))
            Tooltip(button,lambda text=hint:text)
            self.card_buttons[key]=button
        back=ttk.Frame(right);back.pack(fill='x');back.columnconfigure(0,weight=80);back.columnconfigure(1,weight=20)
        ttk.Button(back,text='백업 폴더 열기',command=lambda:self.open_dir(Path(self.backup.get()))).grid(row=0,column=0,sticky='ew',padx=(0,5))
        ttk.Button(back,text='...',width=3,command=lambda:self.pick_directory('backup')).grid(row=0,column=1,sticky='ew')
        ttk.Separator(right).pack(fill='x',pady=(16,5));self.toggles=ttk.Frame(right);self.toggles.pack(fill='x')
        for text,var in [('남캐/동물 제거',self.hide_male),('미보유 모드 표시',self.show_unowned),('미보유 모드도 컬러 표시',self.temp_color)]:
            button=ttk.Checkbutton(self.toggles,text=text,variable=var,style='WBSwitch.TCheckbutton',command=self.filter_changed);button.pack(fill='x',pady=0)
            if var is self.show_unowned:self.unowned_toggle=button
        self.filter_guide=ttk.Label(right,text='켜면 미보유 아이콘을 표시합니다.',foreground=MUTED,font=('맑은 고딕',10));self.filter_guide.pack(anchor='w',pady=(2,0))
        Tooltip(self.unowned_toggle,lambda:'ON: 미보유 리더도 표시합니다. OFF: 보유한 아이콘만 정렬합니다.')
        tools=ttk.Frame(right);tools.pack(fill='x',pady=(6,2))
        self.shortcut_button=ttk.Button(tools,text='단축키 F1',style='Mini.TButton',width=10,command=self.work.shortcuts)
        self.shortcut_button.pack(side='left',expand=True,fill='x')
        self.unclassified_button=ttk.Button(tools,text='미분류 목록',style='Mini.TButton',width=11,command=self.show_unclassified)
        self.unclassified_button.pack(side='left',expand=True,fill='x',padx=(4,0))
        self.add_character(right,'lumiore-right-selected.png',True)
        ttk.Separator(self.outer).grid(row=1,column=0,columnspan=3,sticky='ew')
        self.status_label=ttk.Label(self.outer,textvariable=self.status,foreground=BLUE,font=('맑은 고딕',14,'bold'),padding=(16,12),wraplength=1500)
        self.status_label.grid(row=2,column=0,columnspan=3,sticky='ew')
        self.status.trace_add('write',lambda *_:self.status_label.configure(foreground=BLUE))
        self.update_sk_label();self.update_directories();self.load_cached();self.focus_leader();self.render_roster();self.refresh_selection();root.after(100,self.poll);root.after(300,self.align_controls);root.protocol('WM_DELETE_WINDOW',self.close)
        root.bind('<Activate>',self.studio_activated,add='+')
        if auto:root.after(50,self.startup_scan)
        elif not test:root.after_idle(self.save_prefs)
        if not test:root.after(1000,self.check_updates)
    def patch_complete(self,message):
        self.status.set(message)
        self.status_label.configure(foreground='#FFFF00')

    def mark_applied(self):
        today=time.localtime()
        self.last_applied.set(f'{today.tm_year%100}.{today.tm_mon}.{today.tm_mday}')
        self.date_label.configure(text='최종 모드 적용일 : '+self.last_applied.get())
    def add_character(self,parent,name,right):
        canvas=tk.Canvas(parent,bg=BG,highlightthickness=0,height=566,width=248 if right else 284)
        canvas.pack(side='bottom',fill='x' if right else 'both',expand=not right,pady=(20,0))
        image=Image.open(leader_ui.ASSETS/name).convert('RGBA');image=image.resize((248,round(image.height*248/image.width)),Image.Resampling.LANCZOS)
        origin=(124,0) if right else (142,0);self.character_origins[right]=origin
        photo=ImageTk.PhotoImage(image);self.character_photos.append(photo);canvas.create_image(*origin,image=photo,anchor='n',tags='character')
        self.character_sources[right]=image;self.character_normal_photos[right]=photo
        self.character_canvases[right]=canvas
        canvas.configure(cursor='hand2');canvas.bind('<Button-1>',lambda event:self.character_click(right,'update' in canvas.gettags('current')))
        if not right:canvas.bind('<Configure>',self.layout_left_character)
    def layout_left_character(self,event=None):
        canvas=self.character_canvases[False]
        x=canvas.winfo_width()/2;y=max(0,canvas.winfo_height()-566)
        self.character_origins[False]=(x,y)
        canvas.coords('character',x,y-24 if self.left_glow_photo is not None else y)
        canvas.coords('update',x,y+3)
    def character_click(self,right,on_update=False):
        if (right or on_update) and self.new_release:
            webbrowser.open_new_tab(self.new_release['url']);return
        self.egg_preview(right)
    def check_updates(self):
        if self.update_checked:return
        self.update_checked=True
        def worker():
            try:release=updates.check(VERSION)
            except Exception:return
            self.jobs.put(('update',release))
        threading.Thread(target=worker,daemon=True).start()
    def update_character_glow(self,enabled):
        canvas=self.character_canvases[False]
        if not enabled:
            canvas.itemconfigure('character',image=self.character_normal_photos[False]);self.left_glow_photo=None;self.layout_left_character();return
        if self.left_glow_photo is None:
            artwork=self.character_sources[False]
            padded=Image.new('RGBA',(artwork.width+48,artwork.height+48));padded.alpha_composite(artwork,(24,24))
            alpha=padded.getchannel('A')
            expanded=alpha.filter(ImageFilter.MaxFilter(13)).filter(ImageFilter.GaussianBlur(6))
            outer=ImageChops.subtract(expanded,alpha).point(lambda value:round(value*.48))
            glow=Image.new('RGBA',padded.size,'#ef314f');glow.putalpha(outer);glow.alpha_composite(padded)
            self.left_glow_photo=ImageTk.PhotoImage(glow)
        canvas.itemconfigure('character',image=self.left_glow_photo)
        self.layout_left_character()
    def show_update_notice(self,release):
        self.new_release=release;canvas=self.character_canvases[False]
        self.update_character_glow(bool(release))
        canvas.delete('update')
        if not release:self.update_badge=None;return
        # Render the bundled Jua font directly: no OS font substitution or clipping.
        # Draw at 2x resolution for a smooth 3.5px white outline.
        lines=[]
        for text,size in [('업데이트 가능',80),('클릭!',96)]:
            font=ImageFont.truetype(str(leader_ui.ASSETS/'fonts/Jua-Regular.ttf'),size)
            box=font.getbbox(text,stroke_width=7);lines.append((text,font,box))
        width=max(box[2]-box[0] for _,_,box in lines)+20
        height=sum(box[3]-box[1] for _,_,box in lines)+28
        badge=Image.new('RGBA',(width,height));draw=ImageDraw.Draw(badge);y=10
        for text,font,box in lines:
            draw.text((width-10-box[2],y-box[1]),text,font=font,fill='#ef4d64',stroke_width=7,stroke_fill='white')
            y+=box[3]-box[1]+8
        badge=badge.resize(((badge.width+1)//2,(badge.height+1)//2),Image.Resampling.LANCZOS)
        badge=badge.rotate(12,expand=True,resample=Image.Resampling.BICUBIC)
        if badge.width>246:badge=badge.resize((246,round(badge.height*246/badge.width)),Image.Resampling.LANCZOS)
        self.update_badge=ImageTk.PhotoImage(badge)
        x,y=self.character_origins[False]
        canvas.create_image(x,y+3,image=self.update_badge,anchor='n',tags='update')
    def egg_preview(self,right):
        if self.busy or not self.catalog or not self.mod.get():return
        for item in self.library:
            if item.get('leader_id')!='1224' or item.get('kind')=='dds' or item.get('status')!='분류 완료':continue
            name=item['stable_name']
            match=('Battle/Textures/LeaderSkinVs/' in name) if right else ('pict_leader_' in name)
            if match and Path(item['source']).is_file():
                title='이스터에그-그저 보지를 활짝 벌린 루미오르' if right else '이스터에그-그저 다리를 힘껏 벌린 금은현란'
                self.show_preview_item(dict(item),title);return
    def align_controls(self):
        self.root.update_idletasks()
    def update_sk_label(self):
        valid=specialk_mods.saved_texture_root(self.sk.get()) is not None
        self.sk_search.configure(text='검색 완료' if valid else '폴더 자동 검색',bg='#bd6577' if valid else '#a02d43')
        self.sk_label.configure(text=('…/'+Path(self.sk.get()).name) if valid else '아직 지정하지 않음')
    def search_sk(self,initial=False):
        if self.busy:return
        found=specialk_mods.discover()
        if not found:
            if not initial:self.status.set('Special K 프로필을 찾지 못했습니다. 폴더 변경으로 직접 지정해주세요.')
            return
        choice=sk_picker.choose(self.root,found,self.sk.get())
        if choice is None:return
        self.sk.set(str(choice));self.update_sk_label()
        if not initial:
            self.save_prefs();self.inspect()
    def pick_sk(self):
        if self.busy:return
        value=filedialog.askdirectory(parent=self.root,title='Special K 또는 inject/textures 폴더 선택',initialdir=self.sk.get() or str(Path.home()))
        if not value:return
        try:path=specialk_mods.texture_root(value)
        except ValueError as error:messagebox.showerror('Special K 폴더 확인',str(error),parent=self.root);return
        self.sk.set(str(path));self.update_sk_label();self.save_prefs();self.inspect()
    def refresh_dds_faces(self):
        for lid in {i.get('leader_id') for i in self.library if i.get('kind')=='dds'}:
            path=core.HOME/'state/dds-faces'/f'{lid}.png'
            if lid not in self.photos or not path.exists():continue
            with Image.open(path) as image:
                image=image.convert('RGBA').resize((63,63));gray=ImageOps.grayscale(image)
                yellow=ImageOps.colorize(gray,'#403018','#ffe092').convert('RGBA');yellow.putalpha(image.getchannel('A'))
                self.photos[lid]['normal']=ImageTk.PhotoImage(image);self.photos[lid]['yellow']=ImageTk.PhotoImage(yellow)
    def update_directories(self):
        for key,button,var in self.directory_buttons:
            valid=bool(var.get()) and (bool(self.dat.get()) and Path(self.dat.get()).is_dir() if key=='steam' else Path(var.get()).is_dir())
            button.configure(text='폴더 변경' if valid else '디렉토리 설정 필요',bg='#bd6577' if valid else '#a02d43')
            button.hint.configure(text='' if valid else '←클릭!')
            button.pathlabel.configure(text=var.get() if valid else INSTALL_GUIDE if key=='steam' else '')
    def choose_game_installation(self,folder):
        try:return workflow.resolve_dat(folder)
        except workflow.MultipleInstallations as error:
            candidates=error.candidates
        dialog=tk.Toplevel(self.root);dialog.title('사용할 섀도우버스 설치본 선택');dialog.configure(bg=BG);dialog.transient(self.root)
        ttk.Label(dialog,text='설치본이 여러 개입니다. 사용할 게임 폴더를 선택해주세요.',padding=12).pack(anchor='w')
        choices=tk.Listbox(dialog,width=100,height=min(8,len(candidates)),bg=PANEL,fg=FG,selectbackground='#a02d43',font=('맑은 고딕',11),exportselection=False)
        choices.pack(fill='both',expand=True,padx=12,pady=8)
        for path in candidates:
            store='Steam' if 'steamapps' in [part.casefold() for part in path.parts] else 'Epic / 직접 설치'
            choices.insert('end',store+' · '+str(path.parents[2]))
        result=[]
        def accept(event=None):
            selection=choices.curselection()
            if selection:result.append(candidates[selection[0]]);dialog.destroy()
        controls=ttk.Frame(dialog);controls.pack(fill='x',padx=12,pady=12)
        ttk.Button(controls,text='선택',command=accept).pack(side='right');ttk.Button(controls,text='취소',command=dialog.destroy).pack(side='right',padx=8)
        choices.bind('<Double-Button-1>',accept);choices.bind('<Return>',accept);dialog.bind('<Escape>',lambda e:dialog.destroy())
        choices.selection_set(0);choices.focus_set();dialog.grab_set();self.root.wait_window(dialog)
        return result[0] if result else None
    def pick_directory(self,key):
        if self.busy:return
        var={'steam':self.steam,'mod':self.mod,'backup':self.backup}[key]
        path=filedialog.askdirectory(parent=self.root,title={'steam':'스팀/에픽 설치 폴더 선택','mod':'모드 번들 폴더 선택','backup':'백업 폴더 지정'}[key],initialdir=var.get() or str(core.HOME))
        if not path:return
        if key=='steam':
            try:
                resolved=self.choose_game_installation(path)
                if resolved is None:return
                self.dat.set(str(resolved));self.auto_game_installation=False
                if not self.mod.get():self.mod.set(workflow.saved_bundle(resolved))
            except ValueError as exc:messagebox.showerror('게임 폴더 확인',str(exc),parent=self.root);return
        var.set(path)
        if key!='backup':
            self.stop_checks();self.checks.clear()
            self.catalog=None;self.base=None;self.plans=[];self.items=[]
            if key=='mod':self.library=[];self.picked=[];self.load_cached();self.focus_leader();self.render_roster()
            self.render_files()
        self.update_directories();self.save_prefs();self.root.after_idle(self.align_controls)
        if self.work.card:self.work.sync(True)
        elif key!='backup':self.inspect(startup=True)
        if key!='backup':self.remember_bundle(replace=True)
    def wheel(self,event):
        if getattr(self,'studio_loading',None) is not None:return 'break'
        if str(event.widget).startswith(str(self.roster_view)):target=self.roster_canvas
        elif str(event.widget).startswith(str(self.file_rows)) or event.widget==self.file_canvas:target=self.file_canvas
        else:target=self.canvas
        target.yview_scroll(-int(event.delta/120),'units')
    def load_cached(self):
        self.studio_seen.clear()
        if not self.mod.get():self.library=[];return
        path=core.HOME/'state/mod-library.json'
        if path.exists():
            try:
                root=Path(self.mod.get()).resolve();self.library=[i for i in json.loads(path.read_text(encoding='utf-8')) if Path(i['source']).resolve().is_relative_to(root) and Path(i['source']).is_file() and not card_dds.reserved(Path(i['source']).resolve(),root)]
            except Exception:self.library=[]
    def studio_activated(self,event):
        # Reconcile changes as soon as focus returns, even while the studio stays open.
        if event.widget is self.root:self.studio_due=0
    def poll_studio(self):
        if self.busy:return
        if self.studio_pending:
            future,mod,catalog,library=self.studio_pending
            if not future.done():return
            self.studio_pending=None
            if mod!=self.mod.get() or catalog is not self.catalog or library is not self.library:
                self.studio_due=0
                return
            try:
                changes,checks,errors=future.result()
                if changes:self.merge_studio(changes,checks)
                # Recheck damaged publications in the background without
                # replacing the user's latest status on every polling cycle.
                if errors and changes:self.status.set(errors[0])
            except Exception as exc:
                self.status.set('작업실 변경 확인 실패 · '+str(exc))
            return
        mod=self.mod.get()
        if not mod or time.monotonic()<self.studio_due:return
        self.studio_due=time.monotonic()+1.5
        future=self.work.pool.submit(read_studio_updates,mod,self.catalog,self.base,dict(self.studio_seen),self.library)
        self.studio_pending=(future,mod,self.catalog,self.library)
    def merge_studio(self,changes,checks):
        affected={lid for lid,slot in changes}
        removed={lid:set() for lid in affected}
        added=[]
        for (lid,slot),change in changes.items():
            removed[lid].update(change.removed)
            if change.rows:added.extend(change.rows)
        def keep(item):
            lid=item.get('leader_id')
            if lid not in affected:return True
            key=(lid,item.get('studio_slot'))
            if key in changes and changes[key].rows is not None:return False
            return not removed[lid] or Path(item['source']) not in removed[lid]
        # Preserve cached variants, row objects and selections for other leaders.
        self.library[:]=[i for i in self.library if keep(i)]+added
        self.checks.update(checks)
        self.unclassified_button.configure(text=f"미분류 {sum(i.get('status')!='분류 완료' for i in self.library)}개")
        if self.variant_source is self.library:
            for lid in affected:self.variant_index.pop(lid,None)
        visible={c['id'] for c in self.visible_leaders()}
        self.picked=[lid for lid in self.picked if lid not in affected or lid in visible]
        if visible!={lid for lid,_ in self.icon_cells}:
            self.render_roster()
        else:
            for lid,button in self.icon_cells:
                if lid in affected:button.configure(image=self.photos[lid][self.icon_state(lid)])
        if self.selected in affected:
            if self.selected not in self.picked:self.focus_leader()
            self.refresh_selection()
        elif affected.intersection(self.picked) and not self.work.card:self.render_files()
        for key,value in changes.items():
            # A repaired payload may keep exactly the same notification files.
            if value.token is None:self.studio_seen.pop(key,None)
            else:self.studio_seen[key]=value.token
    def save_prefs(self):
        if not self.test:
            prefs=dict(version=VERSION,extract_directory=self.work.out,last_applied=self.last_applied.get(),preview_position=self.preview_position,roster_split_offset=self.roster_offset,game_install_directory=self.steam.get(),auto_game_installation=self.auto_game_installation,steam_library_directory=self.steam.get(),resolved_game_dat_directory=self.dat.get(),mod_bundle_directory=self.mod.get(),backup_directory=self.backup.get(),special_k_directory=self.sk.get(),show_unowned=self.show_unowned.get(),hide_male_animals=self.hide_male.get(),hide_unowned=self.hide_unowned.get(),color_unowned=self.temp_color.get(),disabled=sorted(self.disabled),sessions=self.sessions,leader_mod_folders=self.slot_folders,selected_mod_slots=self.selected_slots,window_geometry=self.root.geometry())
            core.write_json(self.prefs_path,prefs)
            try:workflow.mirror_preferences(self.dat.get(),prefs)
            except OSError as exc:self.status.set('설정은 사용자 폴더에만 저장했습니다 · '+str(exc))
    def visible_leaders(self):
        owned={i.get('leader_id') for i in self.library if i.get('status')=='분류 완료' or i.get('studio_error')}
        return leader_ui.visible_leaders(self.leaders,self.hide_male.get(),self.hide_unowned.get(),owned)
    def filter_changed(self):
        self.hide_unowned.set(not self.show_unowned.get())
        visible={c['id'] for c in self.visible_leaders()}
        self.picked=[lid for lid in self.picked if lid in visible]
        self.focus_leader()
        self.render_files()
        self.render_roster();self.save_prefs()
    def variants(self,lid=None):
        lid=lid or self.selected
        if self.variant_source is not self.library:
            self.variant_source=self.library
            self.variant_index={}
        if lid in self.variant_index:return self.variant_index[lid]
        folders=workflow.studio_order(self.mod.get(),lid,self.slot_folders.get(lid,[]))
        result=workflow.ordered_variants(self.library,lid,folders)
        self.variant_index[lid]=result
        if lid and result:self.slot_folders[lid]=[v['folder'] for v in result]
        return result
    def icon_state(self,lid):
        owned=bool(self.variants(lid))
        return ('yellow' if lid in self.disabled else 'normal') if owned else ('normal' if self.temp_color.get() else 'gray')
    def render_roster(self):
        self.work.bulk_count()
        for child in self.roster.winfo_children():child.destroy()
        self.icon_cells=[];self.class_areas=[]
        visible=self.visible_leaders()
        for cl,name in enumerate(leader_ui.CLASSES,1):
            row=ttk.Frame(self.roster);row.pack(fill='x');row.columnconfigure(1,weight=1)
            label=ttk.Frame(row,width=124);label.grid(row=0,column=0,sticky='nw',pady=12);label.pack_propagate(False);label.configure(height=44)
            ttk.Label(label,text=name,foreground=MUTED,font=('맑은 고딕',12)).pack(anchor='w')
            area=tk.Frame(row,bg=BG,height=60);area.grid(row=0,column=1,sticky='ew',pady=4);cells=[]
            for c in [i for i in visible if i['classId']==cl]:
                cell=tk.Frame(area,bg=BG);button=tk.Label(cell,image=self.photos[c['id']][self.icon_state(c['id'])],bg=BG,highlightthickness=2,highlightbackground='#e54c68' if c['id'] in self.picked else BG,bd=0,cursor='hand2');button.pack(anchor='w');button.bind('<Button-1>',lambda e,lid=c['id']:self.click_leader(lid,bool(e.state&4)));Tooltip(button,lambda c=c:self.tooltip(c))
                button.bind('<Double-Button-1>',lambda e,lid=c['id']:self.click_leader(lid,True) if e.state&4 else self.open_studio(lid))
                button.bind('<Button-3>',lambda e,lid=c['id']:self.toggle_leader(lid))
                cells.append(cell);self.icon_cells.append((c['id'],button))
            self.class_areas.append((area,cells));area.bind('<Configure>',lambda e,a=area,cs=cells:self.layout_icons(a,cs));self.root.after_idle(lambda a=area,cs=cells:self.layout_icons(a,cs))
            ttk.Separator(self.roster).pack(fill='x')
    def layout_icons(self,area,cells):
        if not area.winfo_exists():return
        width=max(80,area.winfo_width());x=y=row_height=0
        for cell in cells:
            w=max(67,cell.winfo_reqwidth());h=max(67,cell.winfo_reqheight())
            if x and x+w>width:y+=row_height+3;x=0;row_height=0
            cell.place(x=x,y=y);x+=w+3;row_height=max(row_height,h)
        height=max(67,y+row_height)
        if area.winfo_height()!=height:area.configure(height=height)
    def roster_view_changed(self,event=None):
        self.roster_canvas.itemconfigure(self.roster_window,width=self.roster_canvas.winfo_width())
        self.update_roster_scroll()
    def roster_content_changed(self,event=None):
        self.roster_canvas.configure(scrollregion=self.roster_canvas.bbox('all'))
        if self.roster_resize_job:self.root.after_cancel(self.roster_resize_job)
        self.roster_resize_job=self.root.after(60,self.fit_roster_height)
    def fit_roster_height(self):
        self.roster_resize_job=None
        height=self.roster.winfo_reqheight()
        self.roster_content_height=height
        total=self.leader_split.winfo_height()
        if total>280:
            desired=height+self.roster_offset
            self.leader_split.sash_place(0,0,max(100,min(desired,total-187)))
        self.update_roster_scroll()
    def remember_roster_split(self,event=None):
        self.roster_offset=self.leader_split.sash_coord(0)[1]-self.roster.winfo_reqheight()
        self.update_roster_scroll();self.save_prefs()
    def update_roster_scroll(self):
        overflow=self.roster.winfo_reqheight()>self.roster_canvas.winfo_height()+1
        if overflow and not self.roster_scroll.winfo_manager():self.roster_scroll.pack(side='right',fill='y')
        elif not overflow and self.roster_scroll.winfo_manager():
            self.roster_scroll.pack_forget();self.roster_canvas.yview_moveto(0)
    def tooltip(self,c):
        state='미보유'
        variants=self.variants(c['id'])
        if variants:state='비활성화 선택' if c['id'] in self.disabled else '보유 MOD 있음'
        damaged=[str(i) for i,v in enumerate(variants,1) if v.get('error')]
        if damaged:state+=' · '+', '.join(damaged)+'번 저장본 점검 필요'
        return c['name']+' · '+state+'\n'+c['releaseLabel']+'\n왼쪽 클릭: 선택 / 오른쪽 클릭: 활성·비활성 전환\n더블클릭으로 스킨 작업실 열기'
    def refresh_icon_styles(self):
        for lid,button in self.icon_cells:
            button.configure(image=self.photos[lid][self.icon_state(lid)],highlightbackground='#e54c68' if lid in self.picked else BG)
    def focus_leader(self):
        lid=self.picked[-1] if self.picked else '1007'
        self.selected=lid
        self.active_slot=int(self.selected_slots.get(lid,0))
        variants=self.variants()
        self.active_slot=workflow.selected_slot(variants,self.active_slot)
        self.items=variants[self.active_slot]['items'] if variants else []

    def choose_leaders(self,ids):
        if self.busy and not self.discovering:return
        self.work.detail_focus=False
        self.work.selection.clear()
        self.work.update_count()
        self.picked=ids
        self.focus_leader()
        self.work.bulk_count()
        self.refresh_icon_styles()
        self.refresh_selection()

    def click_leader(self,lid,ctrl=False):
        ids=list(self.picked) if ctrl else []
        if lid in ids:ids.remove(lid)
        else:ids.append(lid)
        self.choose_leaders(ids)

    def open_studio(self,lid):
        if getattr(self,'studio_loading',None) is not None:return
        if self.work.card or (self.busy and not self.discovering):return
        if self.picked!=[lid]:self.choose_leaders([lid])
        # An automatically focused variant is not an explicit slot selection.
        damaged=_slot_error(self.variants(lid),self.active_slot)
        slot=self.active_slot+1 if damaged or (self.items and lid in self.selected_slots) else 0
        env=dict(os.environ,WB_STUDIO_OWNER=f'{os.getpid()}:{self.root.winfo_id()}',
                 WB_STUDIO_SLOT=str(slot),WB_STUDIO_GAME=self.dat.get().strip() or self.steam.get().strip(),
                 WB_STUDIO_MOD=self.mod.get().strip(),WB_STUDIO_SK=self.sk.get().strip(),WB_STUDIO_BACKUP=self.backup.get().strip())
        cwd=None
        if getattr(sys,'frozen',False):
            command=[sys.executable,'--studio',lid]
            env['PYINSTALLER_RESET_ENVIRONMENT']='1'
        else:
            cwd=Path(__file__).resolve().parent.parent/'aura-studio'
            script=cwd/'native_app.py'
            if not script.is_file():
                self.status.set('스킨 작업실 실행 파일을 찾을 수 없습니다. '+str(script))
                return
            command=[sys.executable,'-B',str(script),lid]
        self.studio_loading=studio_launch.Opening(self.root,self.byid[lid]['name'],self.studio_opened)
        self.studio_loading.start(env,lambda:subprocess.Popen(command,cwd=cwd,env=env,creationflags=subprocess.CREATE_NO_WINDOW))

    def studio_opened(self,error):
        self.studio_loading=None
        if error:self.status.set(error)

    def toggle_leader(self,lid):
        if self.busy or not self.variants(lid):return
        if lid not in self.picked:
            self.picked=[lid];self.focus_leader()
        self.work.bulk_enabled(lid in self.disabled)

    def choose_slot(self,index):
        if (self.busy and not self.discovering) or not _can_inspect(self.variants(),index):return
        self.active_slot=index;self.selected_slots[self.selected]=index;self.save_prefs();self.plans=[];self.refresh_selection()
    def picked_index(self,lid,variants):
        index=self.active_slot if lid==self.selected else self.selected_slots.get(lid,0)
        return workflow.selected_slot(variants,index)
    def picked_variant(self,lid):
        variants=self.variants(lid)
        return variants[self.picked_index(lid,variants)] if variants else {'items':[]}
    def studio_exclusions(self,errors):
        if not errors:return ''
        leaders=[self.byid.get(lid,{}).get('name') or lid for lid in sorted(errors)]
        names=', '.join(leaders[:3])+(' 외' if len(leaders)>3 else '')
        return f'작업실 저장본 점검 필요 {len(errors)}명 제외 ({names}) · '
    def refresh_connected_dds(self):
        self.library=[i for i in self.library if not i.get('package','').startswith('Special K connected/')]
        self.library+=specialk_mods.scan_connected(self.sk.get(),self.library,self.mod.get())
    def refresh_selection(self):
        variants=self.variants()
        self.active_slot=workflow.selected_slot(variants,self.active_slot)
        self.items=variants[self.active_slot]['items'] if self.selected and self.active_slot<len(variants) else []
        self.render_files()
    @staticmethod
    def purpose(name):
        if name.startswith('Prefabs/LeaderSkin/class_'):return '전투 · Spine 세트'
        if name.startswith('Prefabs/LeaderSkin/vs_'):return '대전 시작 · Spine 세트'
        if 'LeaderSkinVsLow/' in name:return '대전 시작 · 저해상도'
        if 'LeaderSkinLow/' in name:return '전투 · 저해상도'
        if 'LeaderSkinVs/' in name:return '대전 시작 · 정지 이미지'
        if 'pict_leader_' in name:return 'UI · 정지 초상화'
        if 'Thumbnail/' in name:return 'UI · 썸네일'
        if 'deck_set' in name:return 'UI · 덱 설정'
        return 'UI · '+name.rsplit('/',1)[-1]
    def render_files(self):
        if self.work.card:
            self.work.controls()
            return
        self.restore_button.configure(text='적용 전 파일 복원')
        self.plans=[self.checks.get(leader_cache.identity(i),{'status':'검사 중' if self.check_task else '검사 대기'})
                    if leader_cache.eligible(i) else {'status':'Special K'}
                    for i in self.items] if any(leader_cache.eligible(i) for i in self.items) else []
        self.work.track_leaders()
        variants=self.variants();leader=self.byid.get(self.selected)
        is_dds=any(i.get('kind')=='dds' for i in self.items)
        if is_dds and not self.dds_notice.winfo_manager():self.dds_notice.pack(before=self.resource_note,anchor='w',pady=(0,2))
        elif not is_dds and self.dds_notice.winfo_manager():self.dds_notice.pack_forget()
        for i,button in enumerate(self.slots):
            viewable=_can_inspect(variants,i)
            button.configure(text=str(i+1)+('!' if _slot_error(variants,i) else ''),
                             state='normal' if (not self.busy or self.discovering) and viewable else 'disabled',
                             style='Selected.Slot.TButton' if i==self.active_slot and viewable else 'Slot.TButton')
        self.summary.set('리더 스킨 상세정보');self.counts.set(leader['name'] if leader else '');self.missing_label.configure(text='');self.apply_button.configure(state='disabled',text='선택한 모드 수동 적용')
        if len(self.picked)>1 and not self.busy and any(self.picked_variant(lid)['items'] for lid in self.picked):
            self.apply_button.configure(state='normal')
        if not hasattr(self,'file_display_rows'):
            self.file_display_rows=[]
            header=tk.Frame(self.file_rows,bg=PANEL);header.pack(fill='x')
            self.file_header=header
            self.create_file_labels(header,['용도 / 리소스','검사 결과','현재 해시','이미지'],True)
            self.file_rows.bind('<Configure>',lambda e:self.layout_columns(e.width),add='+')
            self.file_empty=ttk.Label(self.file_rows,foreground=MUTED,anchor='center',justify='center',padding=(5,100),wraplength=600)
        if not self.items:
            for row in self.file_display_rows:row.pack_forget()
            error=_slot_error(variants,self.active_slot)
            if error:
                self.missing_label.configure(text=f'{self.active_slot+1}번 저장본 점검 필요',foreground=YELLOW)
                self.file_empty.configure(text=error+'\n리더를 더블클릭해 스킨 작업실에서 이전 저장본을 확인하세요.')
                self.file_empty.pack(fill='x')
                self.detail.set('이 번호는 적용에서 제외됩니다. 다른 정상 번호를 선택할 수 있습니다.')
                return
            message='아이콘을 선택하면 관련 파일과 미리보기가 표시됩니다.' if not leader else '이 리더스킨의 MOD를 가지고 있지 않습니다.'
            self.file_empty.configure(text=message);self.file_empty.pack(fill='x');self.detail.set('');return
        self.file_empty.pack_forget()
        ready=sum(p.get('status')=='적용 준비 완료' for p in self.plans);same=sum(p.get('status')=='이미 적용됨' for p in self.plans);errors=sum(p.get('status')=='확인 필요' for p in self.plans);cleanup=sum(bool(p.get('cleanup')) for p in self.plans)
        disabled=self.selected in self.disabled;session=self.sessions.get(self.selected)
        self.counts.set(f"{leader['name']} · {'Special K DDS' if is_dds and not self.plans else '관련 MOD'} {len(self.items)}개")
        pending=sum(p['status'] in ('검사 중','검사 대기') for p in self.plans)
        missing_text,can_apply=('',False) if pending else leader_ui.missing_notice(self.items,self.plans)
        self.missing_label.configure(text=missing_text,foreground='#89d9b5' if can_apply else YELLOW)
        if is_dds and not self.sk.get():detail='DDS 리더 스킨을 적용하려면 Special K 폴더를 지정하세요.'
        elif is_dds and self.selected=='1007':detail='비활성화 후 적용 시 드라이첸 DDS를 포터블 폴더에 백업하고 Special K에서 제거합니다. 다시 활성화 후 적용하면 복원합니다.'
        else:detail='비활성화 후 적용하면 백업으로 복원합니다. 백업이 없으면 건너뜁니다.' if disabled else f'이미 적용 {same} · 적용 준비 {ready} · 옛 파일 정리 {cleanup} · 확인 필요 {errors}'
        if pending and not disabled:detail=f'백그라운드 검사 중 · {len(self.plans)-pending}/{len(self.plans)}' if self.check_task else '검사 대기'
        self.detail.set(detail)
        for index,item in enumerate(self.items):
            plan=self.plans[index] if index<len(self.plans) else {};state='비활성화 선택' if disabled else plan.get('status','검사 대기');name=item['stable_name']
            try:target=item['target_hash'] if item.get('kind')=='dds' else self.catalog.resolve(name)['hash'] if self.catalog else item.get('target_hash','미검사')
            except ValueError:target='연결 확인 필요'
            if not disabled and state=='적용 준비 완료' and leader_cache.identity(item)[3:]:state='교체 대기'
            values=[('DDS · '+Path(item['source']).name) if item.get('kind')=='dds' else self.purpose(name),state,target[:12]+'…']
            if index>=len(self.file_display_rows):
                row=tk.Frame(self.file_rows,bg=BG);row.labels=self.create_file_labels(row,values)
                self.file_display_rows.append(row);Tooltip(row,lambda r=row:r.detail_tooltip)
            row=self.file_display_rows[index]
            for label,text in zip(row.labels,values):
                if label.cget('text')!=text:label.configure(text=text)
            row.detail_tooltip=name+'\nMOD의 옛 해시: '+item['old_hash']+'\n현재 해시: '+target
            if plan.get('error'):row.detail_tooltip+='\n'+plan['error']
            self.work.leader_row(row,index,item)
            for button in (row.preview_button,row.replace_button):
                button.configure(state='disabled' if self.busy else 'normal')
            if not row.winfo_manager():row.pack(fill='x')
        for row in self.file_display_rows[len(self.items):]:row.pack_forget()
        if not self.busy and is_dds and self.sk.get():self.apply_button.configure(state='normal')
        if not self.busy and ((disabled and session) or (not disabled and self.plans and not pending and not errors and (ready or cleanup))):self.apply_button.configure(state='normal')
    def create_file_labels(self,row,values,header=False):
        self.layout_columns(self.file_rows.winfo_width(),row)
        labels=[]
        for i,text in enumerate(values):
            label=tk.Label(row,text=text,width=1,anchor='w',bg=PANEL if header else BG,fg=MUTED if header or i==2 else FG,font=('Consolas' if i==2 and not header else '맑은 고딕',12),padx=6,pady=9)
            label.grid(row=0,column=i,sticky='ew');labels.append(label)
            if not header and i==0:Tooltip(label,lambda l=label:l.cget('text'))
        if header:
            for i in range(3):
                grip=tk.Frame(row,bg=PANEL,cursor='sb_h_double_arrow',width=8)
                grip.grid(row=0,column=i,sticky='nse')
                grip.bind('<ButtonPress-1>',lambda e,j=i:setattr(self,'drag_column',(j,e.x_root,self.widths[:])))
                grip.bind('<B1-Motion>',self.resize_column)
                grip.bind('<Double-Button-1>',self.reset_columns)
        return labels
    def reset_columns(self,event):
        self.custom_widths=None
        self.layout_columns(self.file_rows.winfo_width())
    def resize_column(self,event):
        i,x,widths=self.drag_column
        minimum=[110,85,75,self.action_width()]
        delta=max(minimum[i]-widths[i],min(event.x_root-x,widths[i+1]-minimum[i+1]))
        w=widths[:];w[i]+=delta;w[i+1]-=delta
        self.custom_widths=w
        self.layout_columns(self.file_rows.winfo_width())
    def action_width(self):
        return getattr(self,'actions_min',214)
    def layout_columns(self,width,only=None):
        if width<10:width=920
        base=self.action_width()
        a,b,_,d=getattr(self,'custom_widths',None) or (round(width*.326),round(width*.204),0,base)
        d=max(base,min(d,width-270))
        room=max(0,width-d)
        a=min(a,max(0,room-160));b=min(b,max(0,room-a-75))
        self.widths=[a,b,room-a-b,d]
        for row in ([only] if only else [self.file_header,*self.file_display_rows]):
            for i,w in enumerate(self.widths):row.columnconfigure(i,minsize=w)
    def log(self,text):self.jobs.put(('log',text))
    def pick(self,var):
        if self.busy:return
        path=filedialog.askdirectory(parent=self.root,initialdir=var.get())
        if path:var.set(path);self.catalog=None;self.plans=[];self.render_files()
    def open_dir(self,path):path.mkdir(parents=True,exist_ok=True);os.startfile(str(path))
    def backup_all_mods(self):
        if self.busy or self.studio_loading is not None:return
        folders=dict(mod=self.mod.get(),sk=self.sk.get(),data=core.HOME,backup=self.backup.get(),dat=self.dat.get())
        selection=dict(disabled=sorted(self.disabled),selected_mod_slots=dict(self.selected_slots),
                       leader_mod_folders={lid:list(paths) for lid,paths in self.slot_folders.items()})
        self.status.set('백업할 모드를 확인하는 중…')
        last=None
        def progress(stage,done,total):
            nonlocal last
            percent=100*done//total if total else 100
            marker=(stage,percent//5)
            if marker!=last:
                last=marker
                self.log(f'{stage} · {percent}%')
        def job():
            return mod_backup.create(version=VERSION,selection=selection,progress=progress,**folders)
        def done(result):
            path,count,dds=result
            summary=f'모든 모드 백업 완료 · 파일 {count:,}개 · Special K DDS {dds:,}개'
            self.patch_complete(summary+' · '+path.name)
            messagebox.showinfo('모든 모드 백업',summary+'\n\n'+str(path),parent=self.root)
        self.run(job,done)

    def run(self,job,done):
        if self.busy:return
        self.busy=True
        for button in (self.apply_button,self.scan_button,self.restore_button,self.backup_all_button):
            button.configure(state='disabled')
        self.render_files()
        self.work.bulk_count()
        def worker():
            try:self.jobs.put(('done',(done,job())))
            except Exception as exc:self.jobs.put(('error',(str(exc),traceback.format_exc())))
        threading.Thread(target=worker,daemon=True).start()
    def show_unclassified(self):
        rows=[i for i in self.library if i.get('status')!='분류 완료']
        win=tk.Toplevel(self.root);win.title(f'미분류 모드 {len(rows)}개')
        body=tk.Text(win,wrap='word',bg=BG,fg=FG,font=('맑은 고딕',11),width=85,height=16,padx=14,pady=12)
        bar=ttk.Scrollbar(win,command=body.yview);bar.pack(side='right',fill='y')
        body.configure(yscrollcommand=bar.set);body.pack(fill='both',expand=True)
        if not rows:body.insert('end','현재 미분류 파일이 없습니다.')
        for i in rows:
            body.insert('end',str(i.get('source',''))+'\n')
            body.insert('end',(i.get('error') or i.get('status') or '확인 필요')+'\n\n','reason')
        body.tag_configure('reason',foreground=YELLOW);body.config(state='disabled')
    def confirm_batch(self,counts):
        if self.test:return True
        response=queue.Queue()
        self.jobs.put(('confirm_batch',(counts,response)))
        return response.get()
    def confirm_dialog(self,counts,response):
        errors=counts.get('studio_errors',{})
        counts={**counts,'skipped':max(0,counts['skipped']-len(errors))}
        note=('리더 파일 교체 {replace}개  ·  변경 없음 {same}개\n'
              '원본 복원 {restore}개  ·  옛 파일 정리 {clean}개\n'
              'Special K 복사 {copy}개  ·  삭제 {delete}개\n'
              '일반 DDS 복사 {generic}개\n'
              '백업이 없어 복원에서 제외한 리더 {skipped}명').format(**counts)
        if errors:
            note+='\n\n'+self.studio_exclusions(errors).removesuffix(' · ')
            note+='\n'+'\n'.join(str(errors[lid]) for lid in sorted(errors)[:3])
        if counts['delete']:note+='\n\nSpecial K의 해당 복사본은 휴지통 없이 삭제합니다.'
        answer=False
        try:answer=messagebox.askokcancel('리더 적용 내역 확인',note,parent=self.root)
        finally:response.put(answer)
    def scan(self):
        if self.work.card:return self.work.apply(all_cards=True)
        if self.busy:return
        try:
            dat=str(workflow.resolve_dat(self.steam.get(),self.dat.get()))
            if not self.mod.get() or not Path(self.mod.get()).is_dir():raise ValueError('모드 번들 폴더를 설정해주세요.')
        except ValueError as exc:
            self.status.set(str(exc));self.update_directories();messagebox.showinfo('디렉토리 설정 필요',str(exc),parent=self.root);return
        copy_generic=False
        if self.sk.get() and (Path(self.mod.get())/card_dds.FOLDER).is_dir():
            copy_generic=messagebox.askyesno('Special K용 추가 복사','리더 적용과 함께 dds_for_specialK의 DDS도 Special K에 복사할까요?\n카드 직접 패치만 사용한다면 아니오를 선택하세요.',parent=self.root)
        self.dat.set(dat);self.save_prefs();mod=self.mod.get();self.plans=[]
        sessions=dict(self.sessions)
        disabled=set(self.disabled);slots=dict(self.selected_slots);folders={k:list(v) for k,v in self.slot_folders.items()};backup=self.backup.get();sk=self.sk.get()
        def job():
            core.guard_game_closed();cat=core.Catalog.scan(dat,self.log,mod=mod);base=core.get_base(cat,self.log);items=core.scan_mods(cat,mod,base,self.log)
            items+=specialk_mods.scan(mod,self.log)
            items+=specialk_mods.scan_connected(sk,items,mod)
            core.write_json(core.HOME/'state/mod-library.json',items)
            for lid in {i.get('leader_id') for i in items if i.get('leader_id') in self.byid}:
                folders[lid]=workflow.studio_order(mod,lid,folders.get(lid,[]))
            result=workflow.apply_enabled(cat,base,[i for i in items if i.get('leader_id') in self.byid and (sk or i.get('kind')!='dds')],disabled,slots,folders,backup,self.log,dds_root=sk,card_base=mod if sk and copy_generic else None,sessions=sessions,confirm=self.confirm_batch)
            return cat,base,items,result
        self.run(job,self.scanned)
    def remember_bundle(self,replace=False):
        if self.test:return
        try:workflow.remember_bundle(self.dat.get(),self.mod.get(),replace)
        except OSError as exc:self.status.set('모드 경로를 앱에만 저장했습니다 · '+str(exc))

    def startup_scan(self):
        if self.busy:
            self.root.after(150,self.startup_scan)
            return
        if not self.test:
            if not self.sk.get():self.search_sk(initial=True)
            self.save_prefs()
        self.remember_bundle()
        self.inspect(startup=True)

    def inspect(self,startup=False):
        """Read-only startup scan makes manual application available independently."""
        if self.work.card and not startup:return self.work.sync(True)
        if self.busy:return
        dat=self.dat.get();mod=self.mod.get();sk=self.sk.get()
        if (not mod or not Path(mod).is_dir()) and not sk and not specialk_mods.disabled_archive('1007').is_dir():
            if startup:self.work.preload()
            return
        def job():
            cat=core.Catalog.scan(dat,self.log,mod=mod) if dat and Path(dat).is_dir() else None;base=core.get_base(cat,self.log) if cat else None;items=core.scan_mods(cat,mod,base,self.log) if cat and mod and Path(mod).is_dir() else []
            items+=specialk_mods.scan(mod,self.log)
            items+=specialk_mods.scan_connected(sk,items,mod)
            core.write_json(core.HOME/'state/mod-library.json',items);return cat,base,items
        def done(result):
            self.catalog,self.base,self.library=result
            self.studio_seen.clear();self.studio_due=0
            self.start_checks();self.refresh_dds_faces()
            damaged=sum(bool(item.get('studio_error')) for item in self.library)
            self.filter_changed();self.save_prefs()
            self.status.set(f'연결 검사 완료 · 작업실 저장본 {damaged}개 점검 필요 · 미분류 목록에서 확인하세요.'
                            if damaged else '연결 검사 완료 · 자동 일괄 적용 또는 캐릭터 선택 후 수동 적용할 수 있습니다.')
            if startup:self.work.preload(self.catalog)
        self.discovering=True
        self.run(job,done)
    def scanned(self,result):
        self.catalog,self.base,self.library,applied=result;self.refresh_connected_dds();self.refresh_dds_faces()
        self.studio_seen.clear();self.studio_due=0
        core.write_json(core.HOME/'state/mod-library.json',self.library)
        errors=applied.get('studio_errors',{})
        summary=self.studio_exclusions(errors)
        if applied.get('cancelled'):
            self.start_checks();self.filter_changed();self.status.set(summary+'적용 취소 · 파일을 변경하지 않았습니다.');return
        self.sessions.update(applied['sessions'])
        for lid in applied.get('restored',[]):self.sessions.pop(lid,None)
        cards=applied.get('cards',{})
        if applied['leaders'] or cards.get('total') or applied.get('dds',{}).get('deleted'):self.mark_applied()
        missing=len(set(applied.get('skipped',[]))-errors.keys())
        self.patch_complete(summary+f"패치 자동 검색·적용 완료 · {applied['leaders']}명 · 복원 {len(applied.get('restored',[]))}명 · 백업 없음 {missing}명 · 파일 {applied['changed']}개 교체 · 옛 파일 {applied['cleaned']}개 정리 · DDS 복사 {applied.get('dds',{}).get('copied',0)}개 / 삭제 {applied.get('dds',{}).get('deleted',0)}개 · 일반 DDS {cards.get('copied',0)}개 복사 / {cards.get('total',0)}개 확인")
        self.start_checks()
        self.filter_changed()
        self.save_prefs()

    def stop_checks(self):
        if self.check_task:
            self.check_task.set()
            self.check_task=None

    def start_checks(self):
        self.stop_checks()
        self.checks={}
        cat=self.catalog
        self.unclassified_button.configure(text=f"미분류 {sum(i.get('status')!='분류 완료' for i in self.library)}개")
        items=[dict(i) for i in self.library if leader_cache.eligible(i)]
        if not cat or not items:return
        task=self.check_task=threading.Event()
        mod=self.mod.get()
        base=self.base
        jobs=self.jobs
        def publish(key,result):
            jobs.put(('leader_result',(task,key,result)))
        def worker():
            try:
                _,stats=leader_cache.inspect_all(cat,base,items,mod,task.is_set,publish)
                jobs.put(('leader_finished',(task,stats,None)))
            except Exception as exc:
                jobs.put(('leader_finished',(task,None,str(exc))))
        # Leave thumbnail workers available while cards and leader checks overlap.
        threading.Thread(target=worker,name='leader-inspection',daemon=True).start()

    def finish_checks(self,task,stats,error):
        if task is not self.check_task:return
        self.check_task=None
        if error:
            self.checks.clear()
            self.status.set('리더 검사 중단 · '+error)
        else:
            unmatched=sum(i.get('status')!='분류 완료' for i in self.library)
            self.unclassified_button.configure(text=f'미분류 {unmatched}개')
            text=f"리더 파일 검사 · 기존 결과 {stats['reused']}개 · 새 검사 {stats['checked']}개 · 확인 필요 {stats['failed']}개 · 미분류 {unmatched}개"
            linked=sum(bool(i.get('from_history')) for i in self.library if i.get('status')=='분류 완료')
            if linked:text+=f' · 이전 목록 연결 {linked}개'
            if stats['warnings']:text+=' · 일부 검사 기록 저장 실패'
            self.logbox.configure(state='normal')
            self.logbox.insert(tk.END,text+'\n')
            self.logbox.see(tk.END)
            self.logbox.configure(state='disabled')
        if not self.work.card:self.render_files()

    def apply_picked(self):
        sk=self.sk.get();backup=self.backup.get();dat=self.dat.get()
        mod=self.mod.get()
        tasks=[];skip=0;errors={};selected=[]
        for lid in self.picked:
            variants=self.variants(lid)
            if not variants:continue
            index=self.picked_index(lid,variants)
            variant=variants[index]
            if variant.get('error'):
                errors[lid]=variant['error']
                continue
            items=variant['items']
            if not items:continue
            dds=all(i.get('kind')=='dds' for i in items)
            off=lid in self.disabled
            session=self.sessions.get(lid)
            if (not sk and any(i.get('kind')=='dds' for i in items)) or (not dds and not self.catalog):
                skip+=1;continue
            tasks.append((lid,items,dds,off,session))
            selected.append((lid,index+1,items))
        if not tasks:
            self.status.set(self.studio_exclusions(errors)+'적용 가능한 리더가 없습니다.');return
        sessions=dict(self.sessions)
        signature=self.catalog.signature if self.catalog else None
        base=self.base
        def check_selection():
            for lid,number,items in selected:
                core.studio_store.guard_selection(mod,lid,number,items)
        def confirm(counts):
            accepted=self.confirm_batch({**counts,'studio_errors':{**counts.get('studio_errors',{}),**errors},
                                         'skipped':counts['skipped']+len(errors)})
            if accepted:check_selection()
            return accepted
        def job():
            core.guard_game_closed()
            cat=None
            if any(not t[2] or (t[3] and t[4] and signature) for t in tasks):
                cat=core.Catalog.scan(dat,self.log)
                if cat.signature!=signature:raise ValueError('게임 패치가 변경되었습니다. 다시 검사하세요.')
            check_selection()
            return workflow.apply_enabled(cat,base,[item for t in tasks for item in t[1]],
                {t[0] for t in tasks if t[3]}, {},{},backup,self.log,dds_root=sk,sessions=sessions,confirm=confirm)
        def done(result):
            if result.get('cancelled'):self.status.set('적용을 취소했습니다.');return
            self.sessions.update(result['sessions'])
            for lid in result['restored']:self.sessions.pop(lid,None)
            if result['leaders']:self.mark_applied()
            self.save_prefs();self.plans=[]
            self.refresh_connected_dds();self.start_checks();self.filter_changed()
            summary=self.studio_exclusions({**errors,**result.get('studio_errors',{})})
            excluded=skip+len(result['skipped'])+len(errors)
            self.patch_complete(summary+f"리더 적용 완료 · {result['leaders']}명 처리 · 복원 {len(result['restored'])}명 · 총 {excluded}명 제외")
        self.run(job,done)

    def apply(self):
        if self.work.card:return self.work.apply()
        if self.busy or not self.selected:return
        mixed=any(i.get('kind')=='dds' for i in self.items) and any(i.get('kind')!='dds' for i in self.items)
        if len(self.picked)>1 or mixed:return self.apply_picked()
        error=_slot_error(self.variants(),self.active_slot)
        if error:
            self.status.set('점검 필요 · '+error)
            return
        if not self.items:return
        mod=self.mod.get();number=self.active_slot+1
        if self.items and all(i.get('kind')=='dds' for i in self.items):
            lid=self.selected;items=list(self.items);disabled=lid in self.disabled;sk=self.sk.get();backup=self.backup.get()
            def job():
                core.studio_store.guard_selection(mod,lid,number,items)
                return workflow.apply_enabled(None,None,items,{lid} if disabled else set(),{},{},backup,dds_root=sk)['dds']
            def done(result):
                self.mark_applied()
                self.refresh_connected_dds();self.refresh_selection();self.save_prefs()
                self.patch_complete(f"Special K 적용 완료 · 복사 {result['copied']}개 · 삭제 {result['deleted']}개")
            self.run(job,done);return
        if not self.catalog:return
        dat=self.dat.get();lid=self.selected;disabled=lid in self.disabled;session=self.sessions.get(lid);signature=self.catalog.signature
        items=[dict(i) for i in self.items];backup=self.backup.get();base=self.base
        def job():
            fresh=core.Catalog.scan(dat,self.log)
            if fresh.signature!=signature:raise ValueError('검사 이후 패치가 변경되었습니다. 패치 재검색부터 실행하세요.')
            core.studio_store.guard_selection(mod,lid,number,items)
            if disabled:
                if not session:raise ValueError('현재 MOD의 적용 전 백업이 없어 자동 복원할 수 없습니다.')
                if not Path(session).is_file():raise ValueError('복원할 백업이 없습니다.')
                workflow.apply_enabled(fresh,base,items,{lid},{},{},backup,sessions={lid:session});return None
            # Cached summaries are for display only. Rebuild from verified files.
            result=workflow.apply_enabled(fresh,base,items,set(),{},{},backup,self.log,sessions={lid:session})
            return result['sessions'].get(lid)
        def done(session_path):
            if session_path:self.sessions[lid]=session_path;self.mark_applied()
            elif disabled:self.sessions.pop(lid,None)
            self.save_prefs();self.start_checks();self.render_files()
            self.patch_complete('적용 전 파일로 복원했습니다.' if disabled else 'MOD 적용 완료' if session_path else '이미 적용된 모드입니다.')
        self.run(job,done)
    def restore(self):
        if self.work.card:return self.work.apply(restore=True)
        if self.busy:return
        path=filedialog.askopenfilename(parent=self.root,title='복원할 session.json 선택',initialdir=self.backup.get(),filetypes=[('백업 기록','session.json')])
        if not path:return
        dat=self.dat.get()
        def job():core.restore(core.Catalog.scan(dat,self.log),path)
        def done(result):self.start_checks();self.render_files();self.patch_complete('적용 전 파일로 복원했습니다.')
        self.run(job,done)
    def preview(self,index):
        if self.busy:return
        item=dict(self.items[index])
        self.show_preview_item(item)
    def show_preview_item(self,item,window_title=None):
        screen=self.root.winfo_screenheight()
        if self.busy:return
        def job():
            if 'card' in item:
                image=card_mode.card_image(*item['card'])
                size=image.size
                image.thumbnail((1000,max(400,min(950,screen-170))),Image.Resampling.LANCZOS)
                return [(item['stable_name'],size,image)]
            import leader_override
            source=leader_override.effective(item)
            return specialk_mods.preview(source) if item.get('kind')=='dds' else core.preview_textures(source)
        def done(images):
            if not images:messagebox.showinfo('미리보기','이 번들에는 표시할 텍스처가 없습니다.',parent=self.root);return
            window=tk.Toplevel(self.root);window.title(window_title or '미리보기 · '+item['stable_name']);window.configure(bg=BG)
            import re
            position=self.preview_position
            if not re.fullmatch(r'[+-]\d+[+-]\d+',position):position=f'+{self.root.winfo_rootx()+40}+{self.root.winfo_rooty()+60}'
            window.geometry(position)
            def remember(event=None):
                if event is not None and event.widget is not window:return
                match=re.search(r'([+-]\d+)([+-]\d+)$',window.geometry())
                if match:self.preview_position=''.join(match.groups())
            def close_preview():remember();self.save_prefs();window.destroy()
            window.bind('<Escape>',lambda e:close_preview());window.bind('<Configure>',remember);window.protocol('WM_DELETE_WINDOW',close_preview)
            selected=tk.StringVar(value=images[0][0]);combo=ttk.Combobox(window,state='readonly',values=[i[0] for i in images],textvariable=selected,width=45);combo.pack(fill='x',padx=12,pady=10);label=tk.Label(window,bg=PANEL);label.pack(padx=12,pady=6);info=tk.Label(window,bg=BG,fg=MUTED,font=('맑은 고딕',12));info.pack(pady=(0,10))
            def show(event=None):
                name,size,image=next(i for i in images if i[0]==selected.get());label.photo=ImageTk.PhotoImage(image);label.configure(image=label.photo);info.configure(text=f'{name} · 원본 {size[0]} × {size[1]}')
            combo.bind('<<ComboboxSelected>>',show);show()
        self.run(job,done)
    def poll(self):
        refresh_details=False
        try:
            while True:
                kind,value=self.jobs.get_nowait()
                if kind=='log':
                    self.logbox.configure(state='normal');self.logbox.insert(tk.END,value+'\n');self.logbox.see(tk.END);self.logbox.configure(state='disabled');self.status.set(value)
                elif kind=='confirm_batch':self.confirm_dialog(*value)
                elif kind=='leader_result':
                    task,key,result=value
                    if task is self.check_task:
                        self.checks[key]=result
                        if not self.work.card and any(leader_cache.eligible(i) and leader_cache.identity(i)==key for i in self.items):
                            refresh_details=True
                elif kind=='leader_finished':self.finish_checks(*value)
                elif kind=='update':self.show_update_notice(value)
                else:
                    self.busy=False;self.discovering=False
                    for button in (self.scan_button,self.restore_button,self.backup_all_button):
                        button.configure(state='normal')
                    self.work.bulk_count()
                    if kind=='done':
                        self.render_files();callback,result=value;callback(result)
                    else:
                        error,trace=value;core.write_json(core.HOME/'state/last-error.json',dict(error=error,traceback=trace));self.render_files();self.status.set('작업 중단 · '+error);messagebox.showerror('작업 중단',error,parent=self.root)
        except queue.Empty:pass
        if refresh_details and self.check_task and not self.work.card:self.render_files()
        self.poll_studio()
        self.root.after(100,self.poll)
    def close(self):
        if self.busy:messagebox.showinfo('작업 중','진행 중인 작업이 끝난 뒤 종료해주세요.',parent=self.root);return
        if getattr(self,'studio_loading',None) is not None:self.studio_loading.finish()
        self.stop_checks()
        self.work.pool.shutdown(wait=False,cancel_futures=True);self.save_prefs();self.root.destroy()

if __name__=='__main__':
    if '--compat-check' in sys.argv:
        report_path=Path(sys.argv[sys.argv.index('--report')+1])
        try:
            import compatibility_check
            compatibility_check.verify(json.loads(Path(sys.argv[sys.argv.index('--compat-check')+1]).read_text(encoding='utf-8')),report_path)
        except Exception:core.write_json(report_path,dict(status='failed',traceback=traceback.format_exc()));sys.exit(1)
        sys.exit(0)
    if '--install-check' in sys.argv:
        report_path=Path(sys.argv[sys.argv.index('--report')+1])
        try:
            cases=json.loads(Path(sys.argv[sys.argv.index('--install-check')+1]).read_text(encoding='utf-8'));catalogs={};checks=[]
            for case in cases:
                dat=workflow.resolve_dat(case['folder']);assert dat==Path(case['expected_dat']).resolve()
                checks.append(dict(store=case['store'],level=case['level'],matched=True))
                if str(dat) in catalogs:continue
                catalog=core.Catalog.scan(dat);assert core.verify_base(catalog,core.KNOWN_BASE)
                resources=[]
                for name in ('UI/Deck/utx_tex_deck_set_leader_1224_char','Battle/Textures/LeaderSkinVs/vs_1224_left','Prefabs/LeaderSkin/class_1224'):
                    entry=catalog.resolve(name);path=catalog.path(entry);before=core.digest(path.read_bytes())
                    env=core.load_bundle(path.read_bytes(),core.KNOWN_BASE,entry['key']);textures=core.objects(env,'Texture2D');assert textures
                    if not name.startswith('Prefabs/'):
                        for texture in textures.values():texture.image.load()
                    assert core.digest(path.read_bytes())==before
                    resources.append(dict(resource=name,textures=len(textures),decoded=True))
                import compatibility_check
                assert compatibility_check.verify_cards(catalog)
                # Compare playable leaders, excluding story-only NPCs and non-selectable units.
                button='UI/ClassChar/utx_btn_class_leader_'
                selectable={name[len(button):] for name in catalog.byname if name.startswith(button) and name[len(button):].isdigit()}
                registered={r['id'] for r in leader_ui.load_leaders()}
                missing=sorted(selectable-registered)
                catalog.ensure_current();catalogs[str(dat)]=dict(selectable_leaders=len(selectable),missing_leaders=missing,direct_card_roundtrip=True,store=case['store'],entries=len(catalog.entries),resources=resources)
            core.write_json(report_path,dict(status='passed',checks=checks,installations=list(catalogs.values()),game_files_modified=False))
        except Exception:core.write_json(report_path,dict(status='failed',traceback=traceback.format_exc()));sys.exit(1)
        sys.exit(0)
    if '--drache-check' in sys.argv:
        report_path=Path(sys.argv[sys.argv.index('--report')+1])
        try:specialk_mods.verify_drache(sys.argv[sys.argv.index('--drache-check')+1],report_path)
        except Exception:core.write_json(report_path,dict(status='failed',traceback=traceback.format_exc()));sys.exit(1)
        sys.exit(0)
    if '--dds-check' in sys.argv:
        report_path=Path(sys.argv[sys.argv.index('--report')+1])
        try:specialk_mods.verify_isolated(sys.argv[sys.argv.index('--dds-check')+1],report_path)
        except Exception:core.write_json(report_path,dict(status='failed',traceback=traceback.format_exc()));sys.exit(1)
        sys.exit(0)
    if '--preview-check' in sys.argv:
        report_path=Path(sys.argv[sys.argv.index('--report')+1])
        try:
            items=json.loads(Path(sys.argv[sys.argv.index('--preview-check')+1]).read_text(encoding='utf-8'))
            results=[]
            for item in items:
                images=core.preview_textures(item)
                assert images,'미리보기 텍스처가 없습니다.'
                results.append(dict(resource=item['stable_name'],textures=len(images),sizes=[size for _,size,_ in images]))
            core.write_json(report_path,dict(status='passed',version=VERSION,previews=results))
        except Exception:
            core.write_json(report_path,dict(status='failed',traceback=traceback.format_exc()));sys.exit(1)
        sys.exit(0)
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('WB.Swap.0.7')
    except Exception:pass
    root=tk.Tk();check='--ui-check' in sys.argv
    if check:root.attributes('-alpha',0.01)
    if not check and getattr(sys,'frozen',False):
        import portable_import
        core.APP_DIR=portable_import.shared_storage(root,core.APP_DIR)
        core.HOME=core.APP_DIR/'data'
    app=App(root,auto=not check,test=check)
    if check:
        report_path=Path(sys.argv[sys.argv.index('--report')+1]) if '--report' in sys.argv else core.HOME/'state/ui-check-v0.5.json'
        def verify():
            try:
                import tempfile
                assert app.steam.get()==app.dat.get()==app.mod.get()==''
                assert app.last_applied.get()=='—'
                for msg in ('카드 패치 완료 · 교체 1개','Special K 적용 완료 · 복사 1개','MOD 적용 완료'):
                    app.patch_complete(msg)
                    assert str(app.status_label.cget('foreground')).upper()=='#FFFF00'
                from unittest.mock import patch
                with patch.object(core,'write_json'),patch.object(app,'refresh_connected_dds'):
                    app.scanned((None,None,[],dict(leaders=10,changed=0,cleaned=0,sessions={})))
                assert app.status.get().startswith('패치 자동 검색·적용 완료 · 10명 · 복원 0명 · 백업 없음 0명 · 파일 0개 교체')
                assert str(app.status_label.cget('foreground')).upper()=='#FFFF00'
                app.status.set('다음 작업')
                assert str(app.status_label.cget('foreground'))==BLUE
                assert not app.work.card
                assert app.work.dnd
                app.work.switch(True);root.update_idletasks()
                assert app.work.card and app.work.cards.winfo_manager() and not app.work.leaders.winfo_manager()
                assert app.card_actions.winfo_manager() and not app.leader_actions.winfo_manager()
                assert app.backup_all_button.cget('text')=='모든 모드 백업'
                assert app.backup_all_button.winfo_rooty()>=app.date_label.winfo_rooty()+app.date_label.winfo_height()
                assert abs(app.backup_all_button.winfo_width()-app.shortcut_button.winfo_width())<=10
                assert abs(app.backup_all_button.winfo_height()-app.shortcut_button.winfo_height())<=2
                for i,(button,label) in enumerate(zip(app.card_buttons.values(),('변경 적용','선택만 적용','전체 복원','선택만 복원'),strict=True)):
                    assert button.cget('text')==label and button.winfo_ismapped()
                    assert button.cget('style')==('Primary.TButton' if i%2==0 else 'TButton')
                    assert button.winfo_width()>=tkfont.Font(font=ttk.Style().lookup(button.cget('style'),'font')).measure(label)+14
                    assert int(button.grid_info()['row'])==i//2 and int(button.grid_info()['column'])==i%2
                assert all(button.instate(['disabled']) for button in app.card_buttons.values())
                assert not app.work.studio.winfo_manager()
                for i in (2,1,0):app.work.view(i);root.update_idletasks()
                app.work.switch(False);root.update_idletasks()
                assert not app.work.card and app.work.leaders.winfo_manager()
                assert app.leader_actions.winfo_manager() and not app.card_actions.winfo_manager()
                assert app.work.studio.winfo_manager() and app.work.studio.cget('state')=='disabled'
                with tempfile.TemporaryDirectory() as card_test:
                    folder=Path(card_test);src=folder/card_dds.FOLDER;src.mkdir()
                    dest=folder/'SK_Res/inject/textures'
                    for n in range(100):(src/f'{n:08X}.dds').write_bytes(b'DDS '+bytes([n]))
                    plan=card_dds.prepare(folder,dest,[])
                    assert not card_dds.apply(plan[:99],folder/'backup')['active']
                    assert not card_dds.installed(folder,dest)
                    card_dds.apply(plan[99:],folder/'backup')
                    assert card_dds.installed(folder,dest)
                normal_origin=app.character_origins[False]
                normal_right=str(app.character_normal_photos[True])
                app.show_update_notice(dict(version='99.0.0',url=updates.RELEASES_URL));root.update_idletasks()
                assert app.character_canvases[False].winfo_rootx()==app.outer.winfo_rootx()
                assert app.character_canvases[False].winfo_width()>=284
                assert app.character_sources[False].width==248 and app.left_glow_photo.width()==296
                x,y=app.character_origins[False]
                assert app.character_canvases[False].coords('character')==[x,y-24]
                assert str(app.character_canvases[True].itemcget('character','image'))==normal_right
                assert app.character_canvases[False].find_withtag('update')
                app.show_update_notice(None)
                assert app.left_glow_photo is None and not app.character_canvases[False].find_withtag('update')
                assert app.character_canvases[False].coords('character')==list(app.character_origins[False])
                assert app.directory_buttons[0][1].pathlabel.cget('text')==INSTALL_GUIDE
                assert app.library==[] and not app.sessions and not app.slot_folders and not app.selected_slots
                assert app.hide_male.get() and app.hide_unowned.get() and not app.show_unowned.get() and not app.temp_color.get()
                assert len(app.leaders)==73 and len(app.slots)==5 and len(app.character_photos)==2
                assert app.font_loaded and 'Jua' in tkfont.families()
                assert [w.cget('text') for w in app.toggles.winfo_children()]==['남캐/동물 제거','미보유 모드 표시','미보유 모드도 컬러 표시']
                assert all(b.cget('text')=='디렉토리 설정 필요' and b.hint.cget('text')=='←클릭!' for _,b,_ in app.directory_buttons)
                assert app.photos['1224']['normal'].width()==63
                root.geometry('1280x1220');root.update();root.update_idletasks()
                for card in (True,False):
                    app.work.switch(card);root.update_idletasks()
                    left,_,right,_=app.work.header.bbox('legend')
                    assert left>=app.work.bw and right<=app.work.header.winfo_width()-app.work.bw
                app.fit_roster_height();root.update_idletasks()
                assert not app.icon_cells and app.icon_state('1007')=='gray'
                app.toggle_leader('1007');assert '1007' not in app.disabled
                initial_sash=app.leader_split.sash_coord(0)[1]
                initial_detail_height=app.details_view.winfo_height()
                app.show_unowned.set(True);app.filter_changed();root.update_idletasks();assert len(app.icon_cells)==52
                assert '1321' not in dict(app.icon_cells) and {'1221','1225','1234'}<=set(dict(app.icon_cells))
                app.hide_male.set(False);app.filter_changed();root.update_idletasks();assert len(app.icon_cells)==73
                assert '1321' in dict(app.icon_cells)
                assert all(b.bind('<Double-Button-1>') for _,b in app.icon_cells)
                def verify_opening(start):
                    opening=app.studio_loading
                    assert opening and root.tk.getboolean(root.attributes('-disabled'))
                    assert opening.fill.cget('bg')==studio_launch.GREEN
                    assert app.wheel(None)=='break'
                    app.work.studio.invoke()
                    start.assert_called_once()
                    with patch.dict(os.environ,{studio_launch.ENV:start.call_args.kwargs['env'][studio_launch.ENV]}):
                        sender=studio_launch.child_signal()
                    sender.send(studio_launch.READY)
                    sender.close()
                    deadline=time.monotonic()+3
                    while app.studio_loading and time.monotonic()<deadline:
                        root.update()
                        time.sleep(.01)
                    assert opening.percent==100 and app.studio_loading is None
                    assert not root.tk.getboolean(root.attributes('-disabled'))
                with patch.object(subprocess,'Popen') as start:
                    app.choose_leaders(['1604','1605']);app.work.studio.invoke();start.assert_not_called()
                    app.choose_leaders(['1605']);app.work.studio.invoke()
                    assert start.call_args.args[0][-1]=='1605' and start.call_args.kwargs['env']['WB_STUDIO_SLOT']=='0'
                    verify_opening(start)
                    app.choose_leaders([])
                app.fit_roster_height();root.update_idletasks()
                assert app.leader_split.sash_coord(0)[1]>initial_sash,(initial_sash,app.leader_split.sash_coord(0),app.roster.winfo_reqheight(),app.leader_split.winfo_height())
                assert app.details_view.winfo_height()<initial_detail_height
                assert app.summary.get()=='리더 스킨 상세정보'
                app.leader_split.sash_place(0,0,120);root.update_idletasks();app.update_roster_scroll();root.update_idletasks()
                assert app.roster_scroll.winfo_manager()=='pack'
                from types import SimpleNamespace
                app.roster_canvas.yview_moveto(0);before=app.roster_canvas.yview()[0]
                app.wheel(SimpleNamespace(widget=app.icon_cells[0][1],delta=-120))
                assert app.roster_canvas.yview()[0]>before
                app.leader_split.sash_place(0,0,350);root.update_idletasks()
                assert abs(app.leader_split.sash_coord(0)[1]-350)<=2
                (core.HOME/'tmp').mkdir(parents=True,exist_ok=True)
                with tempfile.TemporaryDirectory(dir=core.HOME/'tmp') as temp:
                    tmp=Path(temp);app.library=[dict(leader_id='1224',status='분류 완료',source=str(tmp/str(i)/'AB/hash'),stable_name='UI/test',source_sha=str(i),old_hash='A'*26) for i in range(5)]
                    icons_before=[str(w) for _,w in app.icon_cells]
                    app.click_leader('1224');assert app.selected=='1224' and '1224' not in app.disabled
                    assert [str(w) for _,w in app.icon_cells]==icons_before
                    rows_before=[str(w) for w in app.file_display_rows]
                    app.refresh_selection();assert [str(w) for w in app.file_display_rows]==rows_before
                    app.toggle_leader('1224');assert app.icon_state('1224')=='yellow'
                    app.temp_color.set(True);assert app.icon_state('1224')=='yellow'
                    app.toggle_leader('1224');assert app.icon_state('1224')=='normal'
                    app.choose_slot(4);assert app.active_slot==4 and len(app.variants())==5
                    app.prefs_path=tmp/'preferences.json';app.test=False;app.hide_male.set(False);app.show_unowned.set(True);app.hide_unowned.set(False)
                    steam=tmp/'Steam Library';dat=steam/'steamapps/common/ShadowverseWB/ShadowverseWB_Data/Persistent/dat';dat.mkdir(parents=True)
                    app.preview_position='+220+240';app.steam.set(str(steam));app.dat.set(str(dat.resolve()));app.mod.set(str(tmp));app.mark_applied();app.save_prefs();app.test=True
                    with patch.object(subprocess,'Popen') as start:
                        app.work.studio.invoke()
                        assert start.call_args.args[0][-1]=='1224'
                        env=start.call_args.kwargs['env']
                        assert [env['WB_STUDIO_'+key] for key in ('SLOT','GAME','MOD','SK','BACKUP')]==['5',app.dat.get(),app.mod.get(),app.sk.get(),app.backup.get()]
                        verify_opening(start)
                    saved=json.loads(app.prefs_path.read_text(encoding='utf-8'));saved['backup_directory']=str(tmp/'external-backup');core.write_json(app.prefs_path,saved)
                    other=App(tk.Toplevel(root),auto=False,test=True,preferences_path=app.prefs_path)
                    assert other.last_applied.get()==app.last_applied.get()!='—'
                    assert other.selected_slots['1224']==4 and len(other.slot_folders['1224'])==5
                    assert not other.hide_male.get() and not other.hide_unowned.get() and other.temp_color.get()
                    assert other.steam.get()==str(steam) and other.dat.get()==str(dat.resolve()) and other.mod.get()==str(tmp)
                    assert other.directory_buttons[0][1].pathlabel.cget('text')==str(steam)
                    assert INSTALL_GUIDE not in other.directory_buttons[0][1].pathlabel.cget('text')
                    assert Path(other.backup.get())==tmp/'external-backup'
                    assert other.preview_position=='+220+240'
                    other.root.destroy()
                    from unittest.mock import Mock
                    original_preview=app.show_preview_item;app.show_preview_item=Mock();app.catalog=object()
                    old_library=app.library
                    egg_file=tmp/'connected-bundle';egg_file.write_bytes(b'placeholder')
                    app.library=[dict(leader_id='1224',status='분류 완료',source=str(egg_file),stable_name=n) for n in ('UI/ClassChar/utx_pict_leader_1224_00','Battle/Textures/LeaderSkinVs/vs_1224_left')]
                    app.egg_preview(False);assert app.show_preview_item.call_args.args[1]=='이스터에그-그저 다리를 힘껏 벌린 금은현란'
                    app.egg_preview(True);assert app.show_preview_item.call_args.args[1]=='이스터에그-그저 보지를 활짝 벌린 루미오르'
                    app.catalog=None;app.show_preview_item.reset_mock();app.egg_preview(False);app.show_preview_item.assert_not_called()
                    app.show_preview_item=original_preview;app.library=old_library
                report=dict(status='passed',version=VERSION,leaders=len(app.leaders),initial_directories_blank=True,initial_mod_library_empty=True,legacy_settings_not_imported=True,backup_default_inside_portable=True,backup_picker=True,preview_position_persisted=True,easter_egg_requires_connection=True,specialk_controls=True,red_selection_border=True,selection_reuses_widgets=True,install_guide_replaced_by_path=True,roster_auto_height=True,draggable_divider=True,roster_scrollbar_and_wheel=True,unowned_on_means_visible=True,icon_size=63,font_sizes=[10,12,14],slots=5,preferences_round_trip=True,toggle_order=True,font_embedded=True,character_images=2,app_directory=str(app.app_dir),storage_directory=str(core.HOME))
                report.update(studio_launcher=True,studio_loading_lock=True,card_boundary_99_100=True,date_saved=True,startup_only_update_check=True,left_canvas_expanded=True,character_scale_preserved=True,left_glow_update_only=True,update_badge_right_aligned=True)
                report.update(mod_backup_button=True,card_action_grid=True)
                core.write_json(report_path,report)
            except Exception:
                core.write_json(report_path,dict(status='failed',traceback=traceback.format_exc()));root.destroy();sys.exit(1)
            root.destroy()
        root.after(250,verify)
    root.mainloop()
