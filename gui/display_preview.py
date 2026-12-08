"""Local, non-editable chat samples for the existing display-size setting."""
import tkinter as tk
from tkinter import font as tkfont
from gui.theme import COLORS as C


# Deadlock Panorama styles/chat.css, .ChatMessage #MessageContents.Text Label.
GAME_CHAT_FONT_SIZE = 16


class DisplayPreview(tk.Canvas):
    def __init__(self,parent,th,value):
        super().__init__(parent,bg=C['soft'],highlightthickness=1,
                         highlightbackground=C['border'],height=190,takefocus=0)
        self.th,self.value=th,value
        family = th.font.actual('family')
        self.reference_font = tkfont.Font(root=self, family=family, size=-GAME_CHAT_FONT_SIZE, weight='bold')
        self.translation_font = tkfont.Font(root=self, family=family, size=-int(value.get()), weight='bold')
        self.trace=value.trace_add('write',self.draw)
        self.bind('<Configure>',self.draw,add='+')
        self.bind('<Destroy>',self.destroy_trace,add='+')

    def draw(self, *_):
        width = max(100, self.winfo_width())
        size = int(float(self.value.get()))
        self.translation_font.configure(size=-size)
        self.delete('all')
        pad = 24
        right = min(width-pad, pad+760)
        label_height = self.th.font_small.metrics('linespace')
        self.create_text(pad,pad,anchor='nw',text=f'游戏原文参考 · 默认 {GAME_CHAT_FONT_SIZE} px　　译文 · {size} px',
                         fill=C['muted'],font=self.th.font_small)
        reference = self.create_text(pad,pad+label_height+20,anchor='nw',text='队友：Group up and push mid.',
                                     fill=C['fg'],font=self.reference_font,width=max(50,right-pad),
                                     tags='reference')
        bubble_top = self.bbox(reference)[3]+16
        translated = self.create_text(pad+14,bubble_top+12,anchor='nw',text='一起集合推进中路。',
                                      fill=C['ink'],font=self.translation_font,width=max(30,right-pad-28),
                                      tags='translation')
        bubble_bottom = self.bbox(translated)[3]+12
        bubble = self.create_rectangle(pad,bubble_top,right,bubble_bottom,fill=C['paper'],outline=C['border'])
        self.tag_lower(bubble,translated)
        bottom = bubble_bottom+18
        self.create_text(pad,bottom,anchor='nw',text='实际译文显示在局内聊天下方',
                         fill=C['muted'],font=self.th.font_small)
        self.configure(height=bottom+label_height+pad)

    def destroy_trace(self,event):
        if event.widget is self:self.value.trace_remove('write',self.trace)
