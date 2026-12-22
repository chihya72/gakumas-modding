"""Local component picker. Launch with Python 3.12 on Windows."""
import sys
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from types import SimpleNamespace
import gc

sys.path.insert(0, str(Path(__file__).resolve().parent))


def catalog(body):
    rows = []
    for i in body.ids("MonoBehaviour"):
        t = body.data[i]
        host = body.name(i)
        if t.get("rootBones"):
            roots = [body.name(p["m_PathID"]) for p in t["rootBones"]]
            rows.append((roots[0], "物理链", f'{len(roots)} × {len(t["chains"]["layers"])}', host))
        elif "dynamicCollider" in t:
            rows.append((host, "动态骨", str(t["dynamicCollider"]["collisionMask"]), ""))
        elif "staticCollider" in t:
            rows.append((host, "碰撞体", str(t["staticCollider"]["collisionMask"]), str(i)))
        elif "setting" in t:
            kind = body.data[t["m_Script"]["m_PathID"]]["m_ClassName"]
            rows.append((host, "控制器", "", kind.removeprefix("ActorAnimationQuartzDriver")))
    return sorted(rows, key=lambda r: (["物理链", "控制器", "动态骨", "碰撞体"].index(r[1]), r[0]))


class Picker:
    def __init__(self, root, engine):
        self.engine, self.root = engine, root
        self.items, self.parts, self.costumes = [], [], {}
        for file in sorted(engine.LIB.glob("mdl_chr_*-*-*_body")):
            actor, code = file.name[8:-5].split("-", 1)
            self.costumes.setdefault(actor, []).append(code)
        root.title("RC3   同角色物理组嫁接")
        root.geometry("890x665")
        root.minsize(770, 540)
        main = ttk.Frame(root, padding=16)
        main.pack(fill="both", expand=True)
        top = ttk.Frame(main)
        top.pack(fill="x")
        self.actor, self.target, self.donor = [
            ttk.Combobox(top, width=15, state="readonly") for _ in range(3)]
        for label, widget in zip(("角色", "目标服装", "来源服装"), (self.actor, self.target, self.donor)):
            ttk.Label(top, text=label).pack(side="left", padx=(0, 6))
            widget.pack(side="left", padx=(0, 18))
        self.actor["values"] = sorted(self.costumes)
        self.actor.set("hmsz" if "hmsz" in self.costumes else sorted(self.costumes)[0])
        self.actor.bind("<<ComboboxSelected>>", self.change_actor)
        self.donor.bind("<<ComboboxSelected>>", self.load)
        ttk.Label(main, text="筛选部件    例如 Furisode 振袖、Skirt 裙摆、Poncho 披肩、Ribbon 飘带").pack(anchor="w", pady=(16, 4))
        self.query = tk.StringVar()
        self.query.trace_add("write", self.filter)
        ttk.Entry(main, textvariable=self.query).pack(fill="x")
        mid = ttk.Frame(main)
        mid.pack(fill="both", expand=True, pady=8)
        self.table = ttk.Treeview(mid, columns=("name", "kind", "size", "host"), show="headings")
        for col, label, width in zip(self.table["columns"], ("骨名", "类型", "结构 / 掩码", "宿主 / 控制器"), (300, 80, 115, 220)):
            self.table.heading(col, text=label)
            self.table.column(col, width=width)
        scroll = ttk.Scrollbar(mid, command=self.table.yview)
        scroll.pack(side="right", fill="y")
        self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(fill="both", expand=True)
        self.table.bind("<Double-1>", self.add)
        bar = ttk.Frame(main)
        bar.pack(fill="x")
        ttk.Button(bar, text="加入组合", command=self.add).pack(side="left")
        ttk.Button(bar, text="移除选中项", command=self.remove).pack(side="left", padx=8)
        self.rig = tk.BooleanVar()
        ttk.Checkbutton(bar, text="只导出物理结构，不附带来源网格", variable=self.rig).pack(side="right")
        self.basket = tk.Listbox(main, height=5, selectmode="extended", exportselection=False)
        self.basket.pack(fill="x", pady=8)
        ttk.Label(main, text="选择一根链骨会带入关联链、控制器和碰撞依赖。附带网格会叠加到目标服装，接缝需单独适配。").pack(anchor="w")
        self.status = tk.StringVar()
        ttk.Label(main, textvariable=self.status).pack(anchor="w", pady=6)
        ttk.Button(main, text="导出到已有空目录", command=self.export).pack(anchor="e")
        self.change_actor()

    def change_actor(self, *_):
        codes = self.costumes[self.actor.get()]
        for w, key in ((self.target, "cstm-0181"), (self.donor, "cstm-0076")):
            w["values"] = codes
            w.set(key if key in codes else codes[0])
        self.parts.clear()
        self.basket.delete(0, "end")
        self.load()

    def load(self, *_):
        self.items = []
        try:
            file = self.engine.costume_key(self.actor.get(), self.donor.get())
            self.items = catalog(self.engine.Body(self.engine.LIB / file))
            self.status.set("可切换来源服装继续加入部件。切换角色会清空组合。")
        except Exception as exc:
            self.status.set(str(exc))
        self.filter()
        gc.collect()

    def filter(self, *_):
        self.table.delete(*self.table.get_children())
        for row in self.items:
            if self.query.get().casefold().strip() in " ".join(row).casefold():
                self.table.insert("", "end", values=row)

    def add(self, *_):
        for entry in self.table.selection():
            name, kind, _, value = self.table.item(entry, "values")
            if kind == "碰撞体":
                targets = simpledialog.askstring("单独嫁接碰撞体",
                    f"将 {name} 上的碰撞体配给目标服装的哪些动态骨？\n请输入目标骨名，多个用英文逗号分隔。")
                if not targets:
                    continue
                name = "static=" + value + ">" + ",".join(n.strip() for n in targets.split(","))
            item = self.donor.get() + ":" + name
            if item not in self.parts:
                self.parts.append(item)
                self.basket.insert("end", item)

    def remove(self):
        for idx in reversed(self.basket.curselection()):
            self.basket.delete(idx)
            self.parts.pop(idx)

    def export(self):
        if not self.parts:
            return self.status.set("请先把部件加入组合。")
        folder = filedialog.askdirectory(mustexist=True)
        if not folder:
            return
        try:
            if any(Path(folder).iterdir()):
                return self.status.set("请选择空目录，以免混入其他 MOD 文件。")
            self.status.set("正在组合和回读资源包…")
            self.root.update_idletasks()
            report = self.engine.build(SimpleNamespace(actor=self.actor.get(), target=self.target.get(),
                part=self.parts, library=self.engine.LIB, out=Path(folder), rig_only=self.rig.get()))
            count = sum(d["vertices"] for d in report.values())
            self.status.set(f"回读通过，新增 {count} 个顶点。未安装到游戏。")
        except Exception as exc:
            self.status.set("导出失败")
            messagebox.showerror("未完成导出", str(exc))
        finally:
            gc.collect()


if __name__ == "__main__":
    root = tk.Tk()
    try:
        import native_graft
        app = Picker(root, native_graft)
    except Exception as exc:
        messagebox.showerror("无法启动嫁接工具", str(exc))
        root.destroy()
    else:
        root.mainloop()
