"""Shared Tk styling, piece rendering and board coordinates."""
import tkinter as tk
from PIL import Image, ImageDraw, ImageFont, ImageTk

BG, PANEL, INK, MUTED = "#141c22", "#212e37", "#f1f5f4", "#a8bbc5"
MINT, DARK, LIGHT = "#9ce0bf", "#64918b", "#e1e8dc"
FONT = "Microsoft YaHei UI"


def button(parent, name, action, primary=False, **kw):
    return tk.Button(parent, text=name, command=action, cursor="hand2",
                     bg=MINT if primary else PANEL, fg=BG if primary else INK,
                     activebackground=MINT, activeforeground=BG, disabledforeground="#71828b",
                     font=(FONT, 10), bd=0, pady=5, **kw)


def square(x, y, flipped=False):
    if flipped:
        x, y = 7-x, 7-y
    return "abcdefgh"[x] + "87654321"[y]


def draw_board(canvas, size, icons, board, flipped=False, last="", selected=None,
               targets=(), checked=None):
    c, s = canvas, size
    c.delete("all")
    for j in range(8):
        for i in range(8):
            x, y = i*s, j*s
            sq = square(i, j, flipped)
            p = board.get(sq)
            dark = (i+j)%2
            color = DARK if dark else LIGHT
            if sq in (last[:2], last[2:4]):
                color = "#b4c56e" if dark else "#dce792"
            if sq == selected:
                color = "#edc573"
            if p and p == checked:
                color = "#ee907c"
            c.create_rectangle(x, y, x+s, y+s, fill=color, outline="")
            if p:
                c.create_image(x+s/2, y+s/2, image=icons[p], tags=("piece-"+sq,))
            if sq in targets:
                r = 3 if p else s*.38
                c.create_oval(x+r, y+r, x+s-r, y+s-r, outline="#2c6358", width=3,
                              fill="" if p else "#2c6358")
            style = dict(font=("Segoe UI", 8, "bold"), fill=LIGHT if dark else DARK)
            if not i:
                c.create_text(x+3, y+1, text=sq[1], anchor="nw", **style)
            if j == 7:
                c.create_text(x+s-3, y+s-1, text=sq[0], anchor="se", **style)


def sprites(size):
    font = ImageFont.truetype("seguisym.ttf", round(size*.89*3))
    images = {}
    for i, letter in enumerate("kqrbnp"):
        for white in (True, False):
            im = Image.new("RGBA", (size*3, size*3))
            draw = ImageDraw.Draw(im)
            solid = chr(9818+i)
            a, b, c, d = font.getbbox(solid)
            center = ((size*3-c-a)//2, (size*3-d-b)//2)
            draw.text(center, solid, font=font, fill="#fffdf4" if white else "#172430",
                      stroke_width=2, stroke_fill="#172430")
            if white:
                draw.text(center, chr(9812+i), font=font, fill="#172430")
            images[letter.upper() if white else letter] = ImageTk.PhotoImage(
                im.resize((size, size), Image.Resampling.LANCZOS))
    return images
