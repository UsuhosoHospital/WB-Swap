"""Choose a Special K profile without changing the current setting on cancel."""
from pathlib import Path
import tkinter as tk
from tkinter import ttk


def choose(parent, candidates, current=''):
    paths = tuple(dict.fromkeys(Path(path) for path in candidates))
    if len(paths) < 2:
        return paths[0] if paths else None

    dialog = tk.Toplevel(parent)
    dialog.title('Special K 프로필 선택')
    dialog.transient(parent)
    frame = ttk.Frame(dialog, padding=12)
    frame.pack(fill='both', expand=True)
    ttk.Label(frame, text='사용할 Special K 프로필의 텍스처 폴더를 선택해 주세요.').pack(anchor='w')
    body = ttk.Frame(frame)
    body.pack(fill='both', expand=True, pady=10)
    body.columnconfigure(0, weight=1)
    body.rowconfigure(0, weight=1)
    choices = tk.Listbox(body, width=76, height=min(8, len(paths)), exportselection=False,
                         bg='#222c3a', fg='#eaf0fa', selectbackground='#a02d43',
                         selectforeground='white', font=('맑은 고딕', 11), activestyle='none')
    choices.grid(row=0, column=0, sticky='nsew')
    scroll = ttk.Scrollbar(body, orient='horizontal', command=choices.xview)
    scroll.grid(row=1, column=0, sticky='ew')
    choices.configure(xscrollcommand=scroll.set)
    if len(paths) > 8:
        vertical = ttk.Scrollbar(body, orient='vertical', command=choices.yview)
        vertical.grid(row=0, column=1, sticky='ns')
        choices.configure(yscrollcommand=vertical.set)
    for path in paths:
        choices.insert('end', str(path))
    selected = Path(current) if current else None
    index = paths.index(selected) if selected in paths else 0
    choices.selection_set(index)
    choices.activate(index)
    choices.see(index)

    result = None

    def accept(event=None):
        nonlocal result
        selection = choices.curselection()
        if selection:
            result = paths[selection[0]]
            dialog.destroy()

    ttk.Button(frame, text='선택', command=accept, style='Primary.TButton').pack(side='right')
    ttk.Button(frame, text='취소', command=dialog.destroy).pack(side='right', padx=8)
    choices.bind('<Double-Button-1>', accept)
    choices.bind('<Return>', accept)
    dialog.bind('<Escape>', lambda event: dialog.destroy())
    dialog.bind('<MouseWheel>', lambda event: 'break')
    dialog.grab_set()
    choices.focus_set()
    parent.wait_window(dialog)
    return result
