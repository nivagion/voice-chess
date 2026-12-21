"""Shared touch sizing and a scrollable body for portrait setup dialogs."""
import tkinter as tk
from tkinter import ttk
import tkinter.font as tkfont


def configure_touch(root):
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        tkfont.nametofont(name).configure(size=16)
    style = ttk.Style(root)
    style.configure("TButton", padding=(16, 13))
    style.configure("TCheckbutton", padding=(8, 10))
    style.configure("TRadiobutton", padding=(8, 10))
    style.configure("TCombobox", padding=8)
    style.configure("Vertical.TScrollbar", arrowsize=28)
    root.option_add("*TCombobox*Listbox.font", ("Sans", 16))


def size_window(window, width=660, height=920):
    width = min(width, window.winfo_screenwidth() - 40)
    height = min(height, window.winfo_screenheight() - 90)
    window.geometry(f"{width}x{height}")
    window.minsize(min(400, width), min(400, height))


def scroll_body(window):
    container = ttk.Frame(window)
    container.pack(fill="both", expand=True)
    canvas = tk.Canvas(container, highlightthickness=0)
    bar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
    canvas.configure(yscrollcommand=bar.set)
    bar.pack(side="right", fill="y")
    canvas.pack(side="left", fill="both", expand=True)
    body = ttk.Frame(canvas, padding=16)
    item = canvas.create_window((0, 0), window=body, anchor="nw")
    body.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
    canvas.bind("<Configure>", lambda event: canvas.itemconfigure(item, width=event.width))
    canvas.bind("<ButtonPress-1>", lambda event: canvas.scan_mark(event.x, event.y))
    canvas.bind("<B1-Motion>", lambda event: canvas.scan_dragto(event.x, event.y, gain=1))
    canvas.bind("<Button-4>", lambda _event: canvas.yview_scroll(-2, "units"))
    canvas.bind("<Button-5>", lambda _event: canvas.yview_scroll(2, "units"))
    return body
