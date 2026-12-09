"""Native Tk layout pieces matching the approved desktop preview."""
from gui.theme import COLORS as C


def panel(parent, th, *, bg=None, border=False, **kw):
    from gui.material import MaterialFrame
    return MaterialFrame(parent, bg=bg or parent.cget('bg'), highlightthickness=1 if border else 0,
                       highlightbackground=C['border'], **kw)


def text(parent, th, value, *, small=False, muted=False, **kw):
    return th.label(parent, value, bg=parent.cget('bg'),
                    fg=C['muted'] if muted else C['fg'], font=th.font_small if small else th.font, **kw)


def heading(parent, th, title, subtitle='', *, compact=False):
    box=panel(parent,th)
    box.pack(fill='x',pady=(12,14))
    th.label(box,title,fg=C['accent'],font=th.font_title).pack(anchor='w',padx=20)
    box.subtitle=help_text(box,th,subtitle,small=True,muted=True)
    return box


def module(parent, th, title):
    from gui.material import MaterialFrame
    wrap=MaterialFrame(parent,bg=C['bg'],padx=20,pady=16)
    wrap._hover_module=True
    wrap.pack(fill='x',pady=(0,10))
    workspace=getattr(th,'workspace',None)
    if workspace:workspace.register_section(wrap,title)
    return wrap


def section(parent,th,title):
    wrap=module(parent,th,title)
    th.label(wrap,title,font=th.font_heading).pack(anchor='w',pady=(0,14))
    body=panel(wrap,th);body.pack(fill='x')
    return body


def help_text(parent, th, value, **kw):
    """Retain existing explanatory copy as row/module help, without layout height."""
    from gui.interactions import help_for
    label=text(parent,th,value,**kw)
    sources=getattr(parent,'_help_sources',[])
    sources.append(label)
    parent._help_sources=sources
    help_for(parent,lambda:'\n'.join(str(w.cget('text')) for w in sources if w.winfo_exists() and w.cget('text')))
    label.pack=lambda *args,**kwargs:None
    return label


def bordered_button(parent,th,title,command,**pack):
    border=panel(parent,th)
    border.pack(**pack)
    button=th.button(border,title,command)
    button.configure(highlightthickness=0)
    button.pack(fill='both',expand=True)
    return button


def placeholder(entry,variable,th,value):
    hint=th.label(entry.master,value,bg=entry.cget('bg'),fg=C['muted'],font=th.font_small)
    hint._fixed_surface=True
    def update(*_):
        if not entry.winfo_exists():return
        # Combobox popdowns are Tcl windows without a Python Widget object.
        if not variable.get() and str(entry.tk.call('focus')) != str(entry):
            hint.place(x=10,rely=.5,anchor='w')
        else:hint.place_forget()
    hint.bind('<Button-1>',lambda _e:(hint.place_forget(),entry.focus_set()))
    entry.bind('<FocusIn>',update,add='+');entry.bind('<FocusOut>',update,add='+')
    token=variable.trace_add('write',update)
    entry.bind('<Destroy>',lambda event:variable.trace_remove('write',token) if event.widget is entry else None,add='+')
    update()


class EntryCards:
    """Virtualized two-line cards with real buttons, preserving scroll and identity."""
    ROW_HEIGHT=78

    def __init__(self,parent,th,on_select):
        self.th,self.on_select=th,on_select
        self.rows=[];self.buttons={};self.cards={};self.selected_key=None
        self._signature=None;self._view=None;self.tab='formal'
        self._slots=[]
        self._empty=None
        self._row_metrics=None;self._row_height=self.ROW_HEIGHT
        self._height_limit=340
        self.frame=panel(parent,th);self.frame.pack(fill='x')
        head=panel(self.frame,th);head.pack(fill='x')
        self.title=text(head,th,'当前词条',small=True,muted=True);self.title.pack(side='left',padx=13,pady=10)
        self.count=text(head,th,'0 条',small=True,muted=True);self.count.pack(side='right',padx=13)
        th.hairline(self.frame)
        body=panel(self.frame,th);body.pack(fill='x')
        self.canvas=th.tk.Canvas(body,bg=C['panel'],width=1,height=340,highlightthickness=0,yscrollincrement=1)
        self.canvas._hover_surface=True
        self.scroll=th.vertical_scrollbar(body,self._scroll)
        # Reserve the rail before the expanding canvas, including narrow windows.
        self.scroll.pack(side='right',fill='y')
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.canvas.pack(side='left',fill='both',expand=True)
        self.inner=panel(self.canvas,th)
        self.window=self.canvas.create_window((0,0),window=self.inner,anchor='nw')
        self.canvas.bind('<Configure>',lambda _e:self._render())
        self.canvas.bind('<MouseWheel>',self._wheel)

    @property
    def row_height(self):
        metrics=(self.th.font,self.th.font_small,self.th.ui_scale,self.canvas.tk.call('tk','scaling'))
        if metrics != self._row_metrics:
            # Native button padding and Chinese font fallback also scale.
            # Measure unmapped controls once per font/scale, not every scroll.
            title=self.th.tk.Button(self.inner,text='Ag',font=self.th.font,
                relief='flat',bd=0,padx=0,pady=0,highlightthickness=0)
            translation=text(self.inner,self.th,'示例',small=True,muted=True)
            self._row_height=max(self.ROW_HEIGHT,title.winfo_reqheight()+translation.winfo_reqheight()+27)
            title.destroy();translation.destroy()
            self._row_metrics=metrics
        return self._row_height

    def _scroll(self,*args):
        self.canvas.yview(*args);self._render()

    def _wheel(self,event):
        first,last=self.canvas.yview()
        if (event.delta>0 and first<=0) or (event.delta<0 and last>=1):
            return
        self.canvas.yview_scroll(-35 if event.delta>0 else 35,'units');self._render()
        return 'break'

    def set_height(self,height):
        self._height_limit=max(170,min(428,height))
        self.canvas.configure(height=min(self._height_limit,len(self.rows)*self.row_height if self.rows else 125))

    def set_rows(self,rows,selected_key,tab):
        self.rows=rows;self.tab=tab
        self.canvas.configure(height=min(self._height_limit,len(rows)*self.row_height if rows else 125))
        self.title.configure(text={'review':'待核对译文','processed':'处理记录','memory':'旧历史记录'}.get(tab,'当前词条'))
        self.count.configure(text=f'{len(rows)} 条')
        signature=tuple((r['key'],r.get('original'),r.get('translation'),r.get('source'),r.get('status'),r.get('cat')) for r in rows)
        if signature!=self._signature:self._view=None
        self._signature=signature
        self.selected_key=selected_key if any(r['key']==selected_key for r in rows) else None
        self._render();self._paint_selection()

    def _render(self):
        width=max(self.canvas.winfo_width(),100)
        height=max(self.canvas.winfo_height(),170)
        row_height=self.row_height
        total=max(len(self.rows)*row_height,self.canvas.winfo_height() if not self.rows else 0)
        self.canvas.configure(scrollregion=(0,0,width,total))
        first=max(0,min(len(self.rows)-1,int(self.canvas.canvasy(0)//row_height)))
        last=min(len(self.rows),first+height//row_height+2)
        view=(first,last,width,row_height,self._signature,self.tab)
        if view==self._view:return
        self._view=view
        self.buttons={};self.cards={}
        self.canvas.coords(self.window,0,first*row_height)
        self.canvas.itemconfigure(self.window,width=width)
        visible=self.rows[first:last]
        while len(self._slots)<len(visible):
            card=panel(self.inner,self.th,height=row_height)
            card.pack_propagate(False)
            rail=panel(card,self.th,bg=C['panel'],width=3);rail.pack(side='left',fill='y')
            content=panel(card,self.th);content.pack(side='left',fill='both',expand=True,padx=(11,14),pady=11)
            top=panel(content,self.th);top.pack(fill='x')
            source=text(top,self.th,'',small=True,muted=True);source.pack(side='right',padx=(7,0))
            button=self.th.tk.Button(top,text='',command=lambda c=card:self.choose(c._entry_key),bg=C['panel'],fg=C['fg'],
                activebackground=C['card_hi'],activeforeground=C['accent'],font=self.th.font,
                relief='flat',bd=0,padx=0,pady=0,anchor='w',justify='left',highlightthickness=0,cursor='hand2')
            button.pack(side='left',fill='x',expand=True)
            button._hover_surface=True
            zh=text(content,self.th,'',small=True,muted=True)
            zh.pack(fill='x',anchor='w',pady=(5,0))
            for widget in (card,rail,content,top,source,zh):
                widget.bind('<Button-1>',lambda _e,b=button:b.invoke())
                widget.bind('<MouseWheel>',self._wheel)
            button.bind('<MouseWheel>',self._wheel)
            line=panel(card,self.th,bg=C['border'],height=1);line.place(relx=0,rely=1,relwidth=1,anchor='sw')
            self._slots.append(dict(card=card,rail=rail,content=content,top=top,source=source,button=button,translation=zh))
        for parts in self._slots[len(visible):]:parts['card'].pack_forget()
        for row,parts in zip(visible,self._slots):
            key=row['key'];card=parts['card'];card._entry_key=key
            card.configure(height=row_height)
            card.pack(fill='x')
            meta='待确认' if self.tab=='review' else {'accepted':'已加入词库','edited':'已修改','rejected':'已忽略'}.get(row.get('status'),'历史' if self.tab=='memory' else row.get('source_label',''))
            if self.tab=='reference':meta=row.get('cat') or meta
            parts['source'].configure(text=meta)
            original=row.get('original') or key
            parts['button'].configure(text=original if len(original)<=48 else original[:47]+'…')
            translation=str(row.get('translation',''))
            parts['translation'].configure(text=translation if len(translation)<=55 else translation[:54]+'…')
            self.buttons[key]=parts['button']
            self.cards[key]=parts
        if not self.rows:
            if self._empty is None:self._empty=text(self.inner,self.th,'',small=True,muted=True)
            self._empty.configure(text='没有匹配条目' if self.tab=='formal' else '暂无条目')
            self._empty.pack(pady=45)
        elif self._empty is not None:self._empty.pack_forget()
        self._paint_selection()

    def _paint_selection(self):
        for key,parts in self.cards.items():
            active=key==self.selected_key;bg=C['card_hi'] if active else self.frame.cget('bg')
            for name in ('card','content','top','source','button','translation'):parts[name].configure(bg=bg)
            parts['rail'].configure(bg=C['accent'] if active else bg)

    def reveal(self,key):
        index=next(i for i,r in enumerate(self.rows) if r['key']==key)
        row_height=self.row_height
        top=self.canvas.canvasy(0)
        if key not in self.buttons or index*row_height<top or (index+1)*row_height>top+self.canvas.winfo_height():
            self.canvas.yview_moveto(index/max(len(self.rows),1));self._view=None;self._render()
        return self.buttons[key]

    def choose(self,key):
        if key is not None and not any(r['key']==key for r in self.rows):return
        self.selected_key=key;self._paint_selection();self.on_select(key)

