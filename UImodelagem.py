import json
import threading
import tkinter as tk
from tkinter import simpledialog, messagebox, ttk, filedialog

try:
    import simpy
except ImportError:
    simpy = None

class UIModelagem:
    def __init__(self):
        self.contas = []
        self.transacoes = []

    def adicionar_conta(self, conta):
        self.contas.append(conta)

    def atribuir_transacao(self, transacao):
        self.transacoes.append(transacao)


NODE_RADIUS = 40
NODE_FILL = "#f7f3d9"
NODE_OUTLINE = "#333333"
EDGE_COLOR = "#2b7cff"
SELECT_COLOR = "#ff7f50"

VARIABLE_TYPES = ("float", "int", "bool")

def _parse_value(typ: str, raw: str):
    raw = (raw or "").strip()
    if typ == "float":
        return float(raw) if raw else 0.0
    if typ == "int":
        return int(float(raw)) if raw else 0
    if typ == "bool":
        return raw.lower() in ("true", "1", "sim", "yes", "verdadeiro", "s")
    return raw

def _format_value(typ: str, value):
    if typ == "float":
        return f"{value:.2f}"
    if typ == "bool":
        return "Sim" if value else "Não"
    return str(value)

def _default_value(typ: str):
    if typ == "float":
        return 0.0
    if typ == "int":
        return 0
    if typ == "bool":
        return False
    return 0


# --- Model save/load (JSON) ---

MODEL_FORMAT_VERSION = 1


def export_model_to_dict(app):
    """Export current canvas model to a serializable dict (nodes + edges)."""
    nodes = []
    for node in app.nodes:
        vars_ser = []
        for v in node.variables:
            vars_ser.append({
                "name": v["name"],
                "type": v["type"],
                "value": v["value"],
                "allow_negative": v.get("allow_negative", True),
            })
        nodes.append({
            "name": node.name,
            "x": float(node.x),
            "y": float(node.y),
            "variables": vars_ser,
        })
    edges = []
    for edge in app.edges:
        edges.append({
            "src": edge.src.name,
            "dst": edge.dst.name,
            "variable_name": edge.variable_name,
            "amount": edge.amount,
        })
    return {
        "format_version": MODEL_FORMAT_VERSION,
        "nodes": nodes,
        "edges": edges,
    }


def save_model_to_file(app):
    """Save current model to a JSON file (user chooses path)."""
    path = filedialog.asksaveasfilename(
        defaultextension=".json",
        filetypes=[("JSON", "*.json"), ("Todos", "*.*")],
        title="Salvar modelo",
    )
    if not path:
        return
    try:
        data = export_model_to_dict(app)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        messagebox.showinfo("Salvar modelo", f"Modelo salvo em:\n{path}")
    except Exception as e:
        messagebox.showerror("Erro ao salvar", str(e))


def load_model_from_file(path):
    """Load model from a JSON file. Returns dict with keys 'nodes' and 'edges'."""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data


def load_model_into_app(app, model):
    """Replace the canvas contents with nodes/edges from a loaded model dict."""
    if not isinstance(model.get("nodes"), list):
        raise ValueError("O arquivo não contém uma lista de nós válida.")
    if not isinstance(model.get("edges"), list):
        raise ValueError("O arquivo não contém uma lista de transações válida.")

    app.clear_model()
    nodes_by_name = {}
    for nd in model["nodes"]:
        name = nd.get("name", "").strip()
        if not name:
            raise ValueError("Encontrado nó sem nome no arquivo.")
        if name in nodes_by_name:
            raise ValueError(f"Nome de conta duplicado no arquivo: '{name}'.")
        x = float(nd.get("x", 0))
        y = float(nd.get("y", 0))
        variables = [dict(v) for v in nd.get("variables", [])]
        if not variables:
            variables = None
        node = app.create_node(x, y, name=name, variables=variables)
        nodes_by_name[name] = node

    for ed in model["edges"]:
        src_name = ed.get("src", "")
        dst_name = ed.get("dst", "")
        if src_name not in nodes_by_name:
            raise ValueError(f"Transação referencia conta origem inexistente: '{src_name}'.")
        if dst_name not in nodes_by_name:
            raise ValueError(f"Transação referencia conta destino inexistente: '{dst_name}'.")
        src = nodes_by_name[src_name]
        dst = nodes_by_name[dst_name]
        edge = src.connect_to(
            dst,
            variable_name=ed.get("variable_name", ""),
            amount=float(ed.get("amount", 0)),
        )
        app.edges.append(edge)

    app.set_mode("seleção")
    return len(nodes_by_name), len(model["edges"])


def import_model_from_file(app):
    """Open a file dialog and load a model JSON onto the canvas."""
    path = filedialog.askopenfilename(
        filetypes=[("JSON", "*.json"), ("Todos", "*.*")],
        title="Carregar modelo",
    )
    if not path:
        return
    try:
        model = load_model_from_file(path)
        n_nodes, n_edges = load_model_into_app(app, model)
        app.log_message(f"Modelo carregado: {n_nodes} conta(s), {n_edges} transação(ões) — {path}")
        messagebox.showinfo("Carregar modelo", f"Modelo carregado com sucesso.\n{n_nodes} conta(s), {n_edges} transação(ões).")
    except Exception as e:
        messagebox.showerror("Erro ao carregar", str(e))


def run_simulation(model, sim_time, cycle_time):
    """
    Run SimPy simulation on the model. Returns dict with:
      - stats: list of {src, dst, variable_name, amount, executed, blocked}
      - final_state: node_name -> var_name -> value (optional)
    """
    if simpy is None:
        return {"error": "SimPy não instalado. Execute: pip install simpy"}
    nodes_by_name = {n["name"]: n for n in model["nodes"]}
    # state: node_name -> var_name -> current value (numeric only for transfer vars)
    state = {}
    var_meta = {}  # node_name -> var_name -> {type, allow_negative}
    for n in model["nodes"]:
        state[n["name"]] = {}
        var_meta[n["name"]] = {}
        for v in n["variables"]:
            state[n["name"]][v["name"]] = v["value"]
            var_meta[n["name"]][v["name"]] = {"type": v["type"], "allow_negative": v.get("allow_negative", True)}

    stats = []
    for e in model["edges"]:
        stats.append({
            "src": e["src"], "dst": e["dst"],
            "variable_name": e["variable_name"], "amount": float(e["amount"]),
            "executed": 0, "blocked": 0,
        })

    def try_transfer(edge_idx):
        rec = stats[edge_idx]
        src_name, dst_name = rec["src"], rec["dst"]
        var_name, amount = rec["variable_name"], rec["amount"]
        is_self = src_name == dst_name
        src_state = state[src_name]
        dst_state = state[dst_name]
        if var_name not in src_state or var_name not in dst_state:
            return False
        meta_src = var_meta[src_name].get(var_name, {})
        meta_dst = var_meta[dst_name].get(var_name, {})
        typ = meta_src.get("type", "float")
        allow_neg = meta_src.get("allow_negative", True)
        conv = int if typ == "int" else float
        amt = int(round(amount)) if typ == "int" else amount
        if is_self:
            src_state[var_name] = conv(src_state[var_name] + amt)
            return True
        new_src = conv(src_state[var_name] - amt)
        if not allow_neg and new_src < 0:
            return False
        src_state[var_name] = new_src
        dst_state[var_name] = conv(dst_state[var_name] + amt)
        return True

    def edge_process(env, edge_idx):
        rec = stats[edge_idx]
        while env.now < sim_time:
            yield env.timeout(cycle_time)
            if try_transfer(edge_idx):
                rec["executed"] += 1
            else:
                rec["blocked"] += 1

    env = simpy.Environment()
    for i in range(len(stats)):
        env.process(edge_process(env, i))
    env.run(until=sim_time)

    return {"stats": stats, "final_state": state, "sim_time": sim_time}


# --- Simulation results save/load (JSON) ---

def save_simulation_results_to_file(result):
    """Save simulation results dict to a JSON file."""
    if not result:
        messagebox.showwarning("Resultados", "Nenhum resultado de simulação para salvar.")
        return
    path = filedialog.asksaveasfilename(
        defaultextension=".json",
        filetypes=[("JSON", "*.json"), ("Todos", "*.*")],
        title="Salvar resultados da simulação",
    )
    if not path:
        return
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        messagebox.showinfo("Salvar resultados", f"Resultados salvos em:\n{path}")
    except Exception as e:
        messagebox.showerror("Erro ao salvar", str(e))


def load_results_from_file(path):
    """Load simulation results from a JSON file."""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data


class AccountNode:
    def __init__(self, canvas, x, y, name="Conta", variables=None):
        self.canvas = canvas
        self.x = x
        self.y = y
        self.name = name
        if variables is None:
            variables = [{"name": "Saldo", "type": "float", "value": 0.0, "allow_negative": True}]
        self.variables = list(variables)  # list of {"name", "type", "value"}
        self.id_circle = None
        self.id_text = None
        self.id_vars = []  # list of canvas text ids for variable lines
        self.edges = set()
        self.draw()

    def get_variable(self, name):
        for v in self.variables:
            if v["name"] == name:
                return v
        return None

    def get_numeric_variable_name(self):
        """Name of first float/int variable, or 'Saldo' if present."""
        for v in self.variables:
            if v["name"] == "Saldo" and v["type"] in ("float", "int"):
                return v["name"]
        for v in self.variables:
            if v["type"] in ("float", "int"):
                return v["name"]
        return None

    def draw(self):
        if self.id_circle:
            self.canvas.delete(self.id_circle)
            self.canvas.delete(self.id_text)
            for vid in self.id_vars:
                self.canvas.delete(vid)
            self.id_vars.clear()
        x, y = self.x, self.y
        self.id_circle = self.canvas.create_oval(
            x - NODE_RADIUS, y - NODE_RADIUS, x + NODE_RADIUS, y + NODE_RADIUS,
            fill=NODE_FILL, outline=NODE_OUTLINE, width=2
        )
        self.id_text = self.canvas.create_text(x, y - 12, text=self.name, font=("Arial", 10, "bold"))
        bind_items = [self.id_circle, self.id_text]
        line_y = y + 2
        for v in self.variables:
            txt = f"{v['name']}: {_format_value(v['type'], v['value'])}"
            tid = self.canvas.create_text(x, line_y, text=txt, font=("Arial", 8))
            self.id_vars.append(tid)
            bind_items.append(tid)
            line_y += 14
        for item in bind_items:
            self.canvas.tag_bind(item, "<ButtonPress-1>", self.on_press)
            self.canvas.tag_bind(item, "<B1-Motion>", self.on_drag)
            self.canvas.tag_bind(item, "<Double-Button-1>", self.on_double_click)
            self.canvas.tag_bind(item, "<Button-3>", self.on_right_click)

    def on_press(self, event):
        # Store offset from click to node center so node stays under cursor while dragging
        self._drag_offset = (event.x - self.x, event.y - self.y)

    def on_drag(self, event):
        self.x = event.x - self._drag_offset[0]
        self.y = event.y - self._drag_offset[1]
        self.draw()
        for edge in list(self.edges):
            edge.update_position()

    def on_double_click(self, event):
        self.edit_properties()

    def on_right_click(self, event):
        menu = tk.Menu(self.canvas, tearoff=0)
        menu.add_command(label="Editar", command=self.edit_properties)
        menu.add_command(label="Excluir", command=lambda: self.canvas.master.delete_node(self))
        menu.tk_popup(event.x_root, event.y_root)

    def edit_properties(self):
        dlg = NodeEditDialog(self.canvas.master, self.name, self.variables)
        if dlg.result:
            name, variables = dlg.result
            self.name = name
            self.variables = variables
            self.draw()

    def connect_to(self, other, variable_name="", amount=0.0):
        edge = TransactionEdge(self.canvas, self, other, variable_name=variable_name, amount=amount)
        self.edges.add(edge)
        other.edges.add(edge)
        return edge

    def remove_edge(self, edge):
        if edge in self.edges:
            self.edges.remove(edge)

def _common_numeric_variable_names(src: AccountNode, dst: AccountNode):
    """Return variable names that are numeric (float/int) on both nodes."""
    src_names = {v["name"] for v in src.variables if v["type"] in ("float", "int")}
    dst_names = {v["name"] for v in dst.variables if v["type"] in ("float", "int")}
    return sorted(src_names & dst_names)


class TransactionEdge:
    def __init__(self, canvas, src: AccountNode, dst: AccountNode, variable_name="", amount=0.0):
        self.canvas = canvas
        self.src = src
        self.dst = dst
        self.variable_name = variable_name
        self.amount = amount if amount is not None else 0.0
        self.id_line = None
        self.id_label = None
        self.selected = False
        self.draw()
        # register with nodes
        src.edges.add(self)
        dst.edges.add(self)

    def _label_text(self):
        if self.variable_name:
            if isinstance(self.amount, float) and self.amount == int(self.amount):
                return f"{self.variable_name}: {int(self.amount)}"
            return f"{self.variable_name}: {self.amount:.2f}"
        return "trans"

    def _is_self_loop(self):
        return self.src is self.dst

    def draw(self):
        if self.id_line:
            self.canvas.delete(self.id_line)
            self.canvas.delete(self.id_label)
        x, y = self.src.x, self.src.y
        r = NODE_RADIUS
        if self._is_self_loop():
            # Self-loop: curved line to the right of the node
            cx, cy = x + r, y
            loop_w, loop_h = 32, 22
            pts = [cx, cy, cx + loop_w, cy - loop_h, cx + loop_w, cy + loop_h, cx - 2, cy]
            self.id_line = self.canvas.create_line(pts, fill=EDGE_COLOR, width=3, smooth=1, splinesteps=24, arrow=tk.LAST)
            lx, ly = cx + loop_w * 0.5, cy
            self.id_label = self.canvas.create_text(lx, ly - 12, text=self._label_text(), font=("Arial", 9), fill=EDGE_COLOR)
        else:
            x1, y1, x2, y2 = self.src.x, self.src.y, self.dst.x, self.dst.y
            self.id_line = self.canvas.create_line(x1, y1, x2, y2, fill=EDGE_COLOR, width=3, arrow=tk.LAST)
            mx, my = (x1 + x2) / 2, (y1 + y2) / 2
            self.id_label = self.canvas.create_text(mx, my - 10, text=self._label_text(), font=("Arial", 9), fill=EDGE_COLOR)
            lx, ly = mx, my - 10
        for item in (self.id_line, self.id_label):
            self.canvas.tag_bind(item, "<Button-1>", self.on_click)
            self.canvas.tag_bind(item, "<Double-Button-1>", lambda e: self.edit_properties())
            self.canvas.tag_bind(item, "<Button-3>", self.on_right_click)

    def update_position(self):
        x, y = self.src.x, self.src.y
        r = NODE_RADIUS
        if self._is_self_loop():
            cx, cy = x + r, y
            loop_w, loop_h = 32, 22
            pts = [cx, cy, cx + loop_w, cy - loop_h, cx + loop_w, cy + loop_h, cx - 2, cy]
            self.canvas.coords(self.id_line, *pts)
            lx, ly = cx + loop_w * 0.5, cy
            self.canvas.coords(self.id_label, lx, ly - 12)
        else:
            x1, y1, x2, y2 = self.src.x, self.src.y, self.dst.x, self.dst.y
            self.canvas.coords(self.id_line, x1, y1, x2, y2)
            mx, my = (x1 + x2) / 2, (y1 + y2) / 2
            self.canvas.coords(self.id_label, mx, my - 10)

    def on_click(self, event):
        self.canvas.master.select_edge(self)

    def on_right_click(self, event):
        menu = tk.Menu(self.canvas, tearoff=0)
        menu.add_command(label="Editar", command=self.edit_properties)
        menu.add_command(label="Executar Transação", command=lambda: self.canvas.master.execute_transaction(self))
        menu.add_command(label="Excluir Transação", command=lambda: self.canvas.master.delete_edge(self))
        menu.tk_popup(event.x_root, event.y_root)

    def edit_properties(self):
        self.canvas.master.edit_edge(self)

    def set_selected(self, sel: bool):
        self.selected = sel
        color = SELECT_COLOR if sel else EDGE_COLOR
        self.canvas.itemconfig(self.id_line, fill=color)
        self.canvas.itemconfig(self.id_label, fill=color)

    def execute(self):
        """Transfer self.amount of self.variable_name from src to dst. For self-loop, add amount (production)."""
        self._last_error = None
        var_name = self.variable_name
        if not var_name:
            return False
        src_var = self.src.get_variable(var_name)
        dst_var = self.dst.get_variable(var_name)
        if src_var is None or dst_var is None or src_var["type"] not in ("float", "int") or dst_var["type"] not in ("float", "int"):
            return False
        amt = self.amount if src_var["type"] == "float" else int(round(self.amount))
        conv = int if src_var["type"] == "int" else float
        if self._is_self_loop():
            # Recursive: add amount to the same account (e.g. baker produces Pao)
            src_var["value"] = conv(src_var["value"] + amt)
            if not src_var.get("allow_negative", True) and src_var['value'] < 0:
                self._last_error = (
                    f"A variável '{var_name}' na conta '{self.src.name}' não pode ficar negativa "
                    f"(valor atual: {src_var['value']}, transferência: {amt})."
                )
                return False
        else:
            new_src_value = conv(src_var["value"] - amt)
            if not src_var.get("allow_negative", True) and new_src_value < 0:
                self._last_error = (
                    f"A variável '{var_name}' na conta '{self.src.name}' não pode ficar negativa "
                    f"(valor atual: {src_var['value']}, transferência: {amt})."
                )
                return False
            src_var["value"] = new_src_value
            dst_var["value"] = conv(dst_var["value"] + amt)
        self.src.draw()
        self.dst.draw()
        self.canvas.itemconfig(self.id_label, text=self._label_text())
        return True

    def destroy(self):
        self.canvas.delete(self.id_line)
        self.canvas.delete(self.id_label)
        self.src.remove_edge(self)
        if self.src is not self.dst:
            self.dst.remove_edge(self)

class EdgeEditDialog(simpledialog.Dialog):
    def __init__(self, parent, edge: "TransactionEdge"):
        self._edge = edge
        super().__init__(parent, title="Editar Transação")

    def body(self, master):
        common = _common_numeric_variable_names(self._edge.src, self._edge.dst)
        tk.Label(master, text="Variável (origem e destino):").grid(row=0, column=0, sticky="w")
        self.e_var = ttk.Combobox(master, values=common, width=20)
        if self._edge.variable_name and self._edge.variable_name in common:
            self.e_var.set(self._edge.variable_name)
        elif common:
            self.e_var.set(common[0])
        self.e_var.grid(row=0, column=1, padx=4, pady=2)
        tk.Label(master, text="Valor a transferir:").grid(row=1, column=0, sticky="w")
        self.e_amount = tk.Entry(master, width=12)
        self.e_amount.insert(0, str(self._edge.amount))
        self.e_amount.grid(row=1, column=1, padx=4, pady=2)
        return self.e_var

    def apply(self):
        var_name = self.e_var.get().strip()
        raw = self.e_amount.get().strip()
        if not var_name:
            messagebox.showerror("Inválido", "Escolha uma variável.")
            return
        try:
            amount = float(raw)
        except ValueError:
            messagebox.showerror("Inválido", "O valor deve ser um número.")
            return
        #if amount < 0:
        #    messagebox.showerror("Inválido", "O valor deve ser positivo.")
        #    return
        self._edge.variable_name = var_name
        self._edge.amount = amount
        self._edge.draw()


class NodeEditDialog(simpledialog.Dialog):
    def __init__(self, parent, name, variables):
        self._name = name
        self._variables = [dict(v) for v in variables]
        super().__init__(parent, title="Editar Conta")

    def body(self, master):
        tk.Label(master, text="Nome da conta:").grid(row=0, column=0, sticky="w")
        self.e_name = tk.Entry(master, width=25)
        self.e_name.insert(0, self._name)
        self.e_name.grid(row=0, column=1, columnspan=2, sticky="ew", pady=2)

        tk.Label(master, text="Variáveis:", font=("Arial", 9, "bold")).grid(row=1, column=0, columnspan=3, sticky="w", pady=(8, 4))
        self.var_frame = tk.Frame(master)
        self.var_frame.grid(row=2, column=0, columnspan=3, sticky="nsew")
        self.var_rows = []
        for v in self._variables:
            self._add_var_row(v["name"], v["type"], v["value"], v.get("allow_negative", True))
        btn_add = tk.Button(master, text="+ Adicionar variável", command=self._on_add_variable)
        btn_add.grid(row=3, column=0, columnspan=3, pady=8)
        master.columnconfigure(1, weight=1)
        return self.e_name

    def _add_var_row(self, name="", typ="float", value=None, allow_negative=True):
        if value is None:
            value = _default_value(typ)
        row = tk.Frame(self.var_frame)
        row.pack(fill=tk.X, pady=2)
        e_name = tk.Entry(row, width=12)
        e_name.insert(0, name)
        e_name.pack(side=tk.LEFT, padx=(0, 4))
        cbo_type = ttk.Combobox(row, values=VARIABLE_TYPES, state="readonly", width=6)
        cbo_type.set(typ)
        cbo_type.pack(side=tk.LEFT, padx=2)
        e_val = tk.Entry(row, width=10)
        e_val.insert(0, _format_value(typ, value))
        e_val.pack(side=tk.LEFT, padx=2)
        allow_neg_var = tk.BooleanVar(value=allow_negative)
        cb_allow_neg = tk.Checkbutton(row, text="Pode ser negativo", variable=allow_neg_var)
        cb_allow_neg.pack(side=tk.LEFT, padx=(8, 2))
        btn_rem = tk.Button(row, text="Remover", command=lambda r=row: self._remove_row(r))
        btn_rem.pack(side=tk.LEFT)
        self.var_rows.append({"frame": row, "name": e_name, "type": cbo_type, "value": e_val, "allow_negative": allow_neg_var})

    def _remove_row(self, row_frame):
        for i, r in enumerate(self.var_rows):
            if r["frame"] is row_frame:
                r["frame"].destroy()
                self.var_rows.pop(i)
                break

    def _on_add_variable(self):
        self._add_var_row("nova", "float", 0.0, allow_negative=True)

    def apply(self):
        name = self.e_name.get().strip() or "Conta"
        variables = []
        for r in self.var_rows:
            vname = r["name"].get().strip()
            if not vname:
                continue
            typ = r["type"].get()
            raw_val = r["value"].get().strip()
            try:
                val = _parse_value(typ, raw_val)
            except (ValueError, TypeError):
                messagebox.showerror("Inválido", f"Valor inválido para variável '{vname}' (tipo {typ}).")
                return
            variables.append({"name": vname, "type": typ, "value": val, "allow_negative": r["allow_negative"].get()})
        if not variables:
            messagebox.showerror("Inválido", "Adicione pelo menos uma variável.")
            return
        self.result = (name, variables)


class SimulationDialog(tk.Toplevel):
    """Dialog to configure and run a SimPy simulation on the saved or current model."""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self._last_result = None
        self.title("Simulação do modelo")
        self.geometry("520x420")
        self._build_ui()

    def _build_ui(self):
        f = tk.Frame(self, padx=12, pady=12)
        f.pack(fill=tk.BOTH, expand=True)

        tk.Label(f, text="Modelo:", font=("Arial", 9, "bold")).grid(row=0, column=0, sticky="w", pady=(0, 4))
        self.use_current = tk.BooleanVar(value=True)
        tk.Checkbutton(f, text="Usar modelo atual (canvas)", variable=self.use_current, command=self._toggle_file).grid(row=1, column=0, columnspan=2, sticky="w")
        row_file = 2
        tk.Label(f, text="Arquivo do modelo (JSON):").grid(row=row_file, column=0, sticky="w", pady=2)
        self.file_path = tk.StringVar()
        self.entry_file = tk.Entry(f, textvariable=self.file_path, width=45)
        self.entry_file.grid(row=row_file + 1, column=0, sticky="ew", pady=2)
        self.btn_browse = tk.Button(f, text="Procurar...", command=self._browse)
        self.btn_browse.grid(row=row_file + 1, column=1, padx=4)
        f.columnconfigure(0, weight=1)

        tk.Label(f, text="Tempo de simulação:").grid(row=4, column=0, sticky="w", pady=(12, 2))
        self.sim_time_var = tk.StringVar(value="100")
        tk.Entry(f, textvariable=self.sim_time_var, width=12).grid(row=5, column=0, sticky="w", pady=2)
        tk.Label(f, text="(unidades de tempo)").grid(row=5, column=1, sticky="w", padx=4)

        tk.Label(f, text="Ciclo (intervalo entre tentativas por transação):").grid(row=6, column=0, sticky="w", pady=(8, 2))
        self.cycle_time_var = tk.StringVar(value="1.0")
        tk.Entry(f, textvariable=self.cycle_time_var, width=12).grid(row=7, column=0, sticky="w", pady=2)

        btn_run = tk.Button(f, text="Executar simulação", command=self._run_simulation)
        btn_run.grid(row=8, column=0, pady=16, sticky="w")
        btn_save = tk.Button(f, text="Salvar resultados...", command=self._save_results)
        btn_save.grid(row=8, column=1, pady=16, sticky="e")

        tk.Label(f, text="Resultado (gargalos e contagens):", font=("Arial", 9, "bold")).grid(row=9, column=0, columnspan=2, sticky="w", pady=(4, 2))
        self.result_text = tk.Text(f, height=14, width=62, state=tk.DISABLED, wrap=tk.WORD)
        self.result_text.grid(row=10, column=0, columnspan=2, sticky="nsew", pady=2)
        f.rowconfigure(10, weight=1)

        self._toggle_file()

    def _toggle_file(self):
        use = self.use_current.get()
        self.entry_file.config(state="normal" if not use else "disabled")
        self.btn_browse.config(state="normal" if not use else "disabled")

    def _browse(self):
        path = filedialog.askopenfilename(
            filetypes=[("JSON", "*.json"), ("Todos", "*.*")],
            title="Abrir modelo",
        )
        if path:
            self.file_path.set(path)

    def _get_model(self):
        if self.use_current.get():
            return export_model_to_dict(self.app)
        path = self.file_path.get().strip()
        if not path:
            messagebox.showwarning("Modelo", "Informe o arquivo do modelo ou marque 'Usar modelo atual'.")
            return None
        try:
            return load_model_from_file(path)
        except Exception as e:
            messagebox.showerror("Erro ao carregar", str(e))
            return None

    def _run_simulation(self):
        model = self._get_model()
        if model is None:
            return
        if not model.get("nodes") or not model.get("edges"):
            messagebox.showwarning("Modelo", "O modelo não tem nós ou transações.")
            return
        try:
            sim_time = float(self.sim_time_var.get())
            cycle_time = float(self.cycle_time_var.get())
        except ValueError:
            messagebox.showerror("Erro", "Tempo de simulação e ciclo devem ser números.")
            return
        if sim_time <= 0 or cycle_time <= 0:
            messagebox.showerror("Erro", "Tempo e ciclo devem ser positivos.")
            return

        self._last_result = None
        self.result_text.config(state=tk.NORMAL)
        self.result_text.delete("1.0", tk.END)
        self.result_text.insert(tk.END, "Executando simulação...\n")
        self.result_text.config(state=tk.DISABLED)
        self.update_idletasks()

        def run():
            result = run_simulation(model, sim_time, cycle_time)
            self.after(0, lambda: self._show_result(result))

        threading.Thread(target=run, daemon=True).start()

    def _save_results(self):
        if not self._last_result:
            messagebox.showwarning("Resultados", "Nenhum resultado para salvar. Execute uma simulação primeiro.")
            return
        save_simulation_results_to_file(self._last_result)

    def _show_result(self, result):
        self._last_result = result
        self.result_text.config(state=tk.NORMAL)
        self.result_text.delete("1.0", tk.END)
        if result.get("error"):
            self.result_text.insert(tk.END, result["error"])
            self.result_text.config(state=tk.DISABLED)
            return
        stats = result["stats"]
        sim_time = result["sim_time"]
        lines = [f"Simulação até t = {sim_time}", ""]
        total_exec = 0
        total_blocked = 0
        for r in stats:
            total_exec += r["executed"]
            total_blocked += r["blocked"]
        lines.append(f"Total de execuções: {total_exec}  |  Total bloqueados: {total_blocked}")
        lines.append("")
        lines.append("Por transação (origem -> destino | variável: valor):")
        lines.append("-" * 50)
        for r in stats:
            label = f"{r['src']} -> {r['dst']} | {r['variable_name']}: {r['amount']}"
            lines.append(f"  {label}")
            lines.append(f"    Executadas: {r['executed']}  |  Bloqueadas: {r['blocked']}")
            if r["blocked"] > 0:
                total_att = r["executed"] + r["blocked"]
                pct = 100 * r["blocked"] / total_att if total_att > 0 else 0
                lines.append(f"    >>> Gargalo: {pct:.1f}% das tentativas bloqueadas")
            lines.append("")
        lines.append("Gargalos: transações que não puderam executar por falta de saldo (variável não pode ficar negativa).")
        self.result_text.insert(tk.END, "\n".join(lines))
        self.result_text.config(state=tk.DISABLED)


class SimulationAnalysisDialog(tk.Toplevel):
    """Dialog to load simulation results JSON and suggest improvements for bottlenecks."""

    def __init__(self, parent):
        super().__init__(parent)
        self.title("Análise de simulação")
        self.geometry("520x420")
        self._build_ui()

    def _build_ui(self):
        f = tk.Frame(self, padx=12, pady=12)
        f.pack(fill=tk.BOTH, expand=True)

        tk.Label(f, text="Arquivo de resultados (JSON):", font=("Arial", 9, "bold")).grid(row=0, column=0, sticky="w")
        self.file_path = tk.StringVar()
        self.entry_file = tk.Entry(f, textvariable=self.file_path, width=45)
        self.entry_file.grid(row=1, column=0, sticky="ew", pady=2)
        tk.Button(f, text="Procurar...", command=self._browse).grid(row=1, column=1, padx=4)
        f.columnconfigure(0, weight=1)

        tk.Button(f, text="Analisar resultados", command=self._run_analysis).grid(row=2, column=0, columnspan=2, pady=12)

        tk.Label(f, text="Recomendações:", font=("Arial", 9, "bold")).grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 2))
        self.result_text = tk.Text(f, height=18, width=62, state=tk.DISABLED, wrap=tk.WORD)
        self.result_text.grid(row=4, column=0, columnspan=2, sticky="nsew", pady=2)
        f.rowconfigure(4, weight=1)

    def _browse(self):
        path = filedialog.askopenfilename(
            filetypes=[("JSON", "*.json"), ("Todos", "*.*")],
            title="Abrir resultados da simulação",
        )
        if path:
            self.file_path.set(path)

    def _run_analysis(self):
        path = self.file_path.get().strip()
        if not path:
            messagebox.showwarning("Resultados", "Informe o arquivo de resultados da simulação.")
            return
        try:
            result = load_results_from_file(path)
        except Exception as e:
            messagebox.showerror("Erro ao carregar", str(e))
            return
        self._show_analysis(result)

    def _show_analysis(self, result):
        self.result_text.config(state=tk.NORMAL)
        self.result_text.delete("1.0", tk.END)
        if result.get("error"):
            self.result_text.insert(tk.END, result["error"])
            self.result_text.config(state=tk.DISABLED)
            return
        stats = result.get("stats", [])
        final_state = result.get("final_state", {})
        sim_time = result.get("sim_time", "?")
        if not stats:
            self.result_text.insert(tk.END, "Nenhum dado de estatísticas na simulação.")
            self.result_text.config(state=tk.DISABLED)
            return

        lines = [f"Análise de gargalos para simulação até t = {sim_time}", ""]
        # Order edges by blocked desc
        ordered = sorted(stats, key=lambda r: r.get("blocked", 0), reverse=True)
        top = [r for r in ordered if r.get("blocked", 0) > 0]
        if not top:
            lines.append("Nenhum gargalo detectado: nenhuma transação foi bloqueada por falta de saldo.")
        else:
            lines.append("Transações com bloqueios (possíveis gargalos):")
            lines.append("-" * 50)
            for r in top:
                src = r["src"]
                dst = r["dst"]
                var_name = r.get("variable_name", "")
                amt = r.get("amount", 0)
                execs = r.get("executed", 0)
                blocked = r.get("blocked", 0)
                total = execs + blocked
                pct = 100 * blocked / total if total > 0 else 0
                lines.append(f"{src} -> {dst} | {var_name}: {amt}")
                lines.append(f"  Executadas: {execs}  |  Bloqueadas: {blocked}  ({pct:.1f}% bloqueadas)")
                src_vars = final_state.get(src, {})
                cur_val = src_vars.get(var_name, "desconhecido")
                lines.append(f"  Valor final em '{src}.{var_name}': {cur_val}")
                # Recommendations
                recs = []
                if blocked > execs:
                    recs.append("Aumentar a capacidade de produção/estoque na origem.")
                if amt > 1:
                    recs.append("Reduzir o valor transferido por operação ou aumentar a frequência de produção.")
                if execs == 0:
                    recs.append("Verificar se a origem recebe insumos suficientes (pode faltar produção anterior).")
                if isinstance(cur_val, (int, float)) and cur_val == 0:
                    recs.append("Adicionar estoque inicial maior ou transação recursiva de produção para esta conta.")
                if not recs:
                    recs.append("Avaliar priorização entre transações que consomem a mesma variável desta conta.")
                lines.append("  Recomendações:")
                for rec in recs:
                    lines.append(f"    - {rec}")
                lines.append("")

        self.result_text.insert(tk.END, "\n".join(lines))
        self.result_text.config(state=tk.DISABLED)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Designer de Contas e Transações")
        self.geometry("1000x700")
        self.nodes = []
        self.edges = []
        self.current_mode = tk.StringVar(value="seleção")  # seleção, criar, conectar
        self.connect_src = None
        self.selected_edge = None
        self._build_ui()

    def _build_ui(self):
        toolbar = tk.Frame(self)
        toolbar.pack(side=tk.TOP, fill=tk.X)

        btn_create = tk.Button(toolbar, text="Criar Conta", command=lambda: self.set_mode("criar"))
        btn_create.pack(side=tk.LEFT, padx=4, pady=4)
        btn_connect = tk.Button(toolbar, text="Modo Conectar", command=lambda: self.set_mode("conectar"))
        btn_connect.pack(side=tk.LEFT, padx=4, pady=4)
        btn_select = tk.Button(toolbar, text="Modo Seleção", command=lambda: self.set_mode("seleção"))
        btn_select.pack(side=tk.LEFT, padx=4, pady=4)
        btn_sim = tk.Button(toolbar, text="Exemplo Padaria", command=self.create_bakery_example)
        btn_sim.pack(side=tk.LEFT, padx=8)
        tk.Button(toolbar, text="Salvar modelo", command=lambda: save_model_to_file(self)).pack(side=tk.LEFT, padx=4)
        tk.Button(toolbar, text="Carregar modelo", command=lambda: import_model_from_file(self)).pack(side=tk.LEFT, padx=4)
        tk.Button(toolbar, text="Simulação", command=self._open_simulation_dialog).pack(side=tk.LEFT, padx=4)
        tk.Button(toolbar, text="Análise simulação", command=self._open_analysis_dialog).pack(side=tk.LEFT, padx=4)

        lbl = tk.Label(toolbar, textvariable=self.current_mode)
        lbl.pack(side=tk.RIGHT, padx=8)

        main = tk.PanedWindow(self, orient=tk.HORIZONTAL)
        main.pack(fill=tk.BOTH, expand=True)

        self.canvas = tk.Canvas(main, bg="#ffffff")
        self.canvas.master = self  # backref for callbacks
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.canvas.bind("<Button-1>", self.on_canvas_click)

        right_frame = tk.Frame(main, width=220)
        main.add(self.canvas)
        main.add(right_frame)
        main.paneconfig(right_frame, width=220, minsize=180)

        tk.Label(right_frame, text="Registro de Simulação").pack(anchor="nw")
        self.log = tk.Text(right_frame, height=20, state=tk.DISABLED)
        self.log.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)

        tk.Label(right_frame, text="Controles da Transação Selecionada").pack(anchor="nw")
        edge_frame = tk.Frame(right_frame)
        edge_frame.pack(fill=tk.X, padx=4, pady=4)
        tk.Button(edge_frame, text="Executar Selecionada", command=self.execute_selected_edge).pack(fill=tk.X, pady=2)
        tk.Button(edge_frame, text="Excluir Selecionada", command=self.delete_selected_edge).pack(fill=tk.X, pady=2)

    def set_mode(self, mode):
        self.current_mode.set(mode)
        self.connect_src = None
        if self.selected_edge:
            self.selected_edge.set_selected(False)
            self.selected_edge = None

    def clear_model(self):
        """Remove all nodes and edges from the canvas without per-item log messages."""
        for edge in list(self.edges):
            edge.destroy()
        self.edges.clear()
        for node in list(self.nodes):
            for item in (node.id_circle, node.id_text):
                if item:
                    self.canvas.delete(item)
            for vid in node.id_vars:
                self.canvas.delete(vid)
        self.nodes.clear()
        self.connect_src = None
        self.selected_edge = None

    def on_canvas_click(self, event):
        mode = self.current_mode.get()
        if mode == "criar":
            self.create_node(event.x, event.y)
        elif mode == "conectar":
            clicked = self.find_node_at(event.x, event.y)
            if clicked:
                if not self.connect_src:
                    self.connect_src = clicked
                    # highlight
                    self.canvas.itemconfig(clicked.id_circle, outline=SELECT_COLOR)
                else:
                    edge = self.connect_src.connect_to(clicked)
                    self.edges.append(edge)
                    if clicked is self.connect_src:
                        self.log_message(f"Transação recursiva criada {self.connect_src.name} -> {self.connect_src.name}")
                    else:
                        self.log_message(f"Transação criada {self.connect_src.name} -> {clicked.name}")
                    self.edit_edge(edge)
                    # reset highlight
                    self.canvas.itemconfig(self.connect_src.id_circle, outline=NODE_OUTLINE)
                    self.connect_src = None

    def create_node(self, x, y, name="Conta", variables=None):
        node = AccountNode(self.canvas, x, y, name, variables)
        self.nodes.append(node)
        return node

    def find_node_at(self, x, y):
        for node in reversed(self.nodes):
            dx = x - node.x
            dy = y - node.y
            if dx*dx + dy*dy <= NODE_RADIUS*NODE_RADIUS:
                return node
        return None

    def select_edge(self, edge: TransactionEdge):
        if self.selected_edge:
            self.selected_edge.set_selected(False)
        self.selected_edge = edge
        edge.set_selected(True)

    def edit_edge(self, edge: TransactionEdge):
        EdgeEditDialog(self, edge)

    def execute_transaction(self, edge: TransactionEdge):
        if not edge.variable_name:
            messagebox.showinfo("Editar transação", "Defina a variável e o valor na transação (clique com o botão direito → Editar).")
            return
        if edge.execute():
            amt = edge.amount
            txt = f"{int(amt)}" if isinstance(amt, float) and amt == int(amt) else f"{amt:.2f}"
            self.log_message(f"Executado {edge.src.name} -> {edge.dst.name} ({edge.variable_name}): {txt}")
        else:
            msg = getattr(edge, "_last_error", None) or "Variável inválida ou inexistente nas duas contas."
            messagebox.showerror("Erro", msg)

    def execute_selected_edge(self):
        if not self.selected_edge:
            messagebox.showinfo("Nenhuma seleção", "Nenhuma transação selecionada.")
            return
        self.execute_transaction(self.selected_edge)

    def delete_edge(self, edge: TransactionEdge):
        if edge in self.edges:
            edge.destroy()
            self.edges.remove(edge)
            self.log_message(f"Transação excluída {edge.src.name} -> {edge.dst.name}")
            if self.selected_edge is edge:
                self.selected_edge = None

    def delete_selected_edge(self):
        if not self.selected_edge:
            messagebox.showinfo("Nenhuma seleção", "Nenhuma transação selecionada.")
            return
        self.delete_edge(self.selected_edge)

    def delete_node(self, node: AccountNode):
        # remove edges first
        for edge in list(node.edges):
            self.delete_edge(edge)
        # delete visuals
        for item in (node.id_circle, node.id_text,):
            self.canvas.delete(item)
        for vid in node.id_vars:
            self.canvas.delete(vid)
        if node in self.nodes:
            self.nodes.remove(node)
        self.log_message(f"Conta excluída {node.name}")

    def log_message(self, text):
        self.log.config(state=tk.NORMAL)
        self.log.insert(tk.END, text + "\n")
        self.log.see(tk.END)
        self.log.config(state=tk.DISABLED)

    def _open_simulation_dialog(self):
        dlg = SimulationDialog(self, self)
        dlg.transient(self)

    def _open_analysis_dialog(self):
        dlg = SimulationAnalysisDialog(self)
        dlg.transient(self)

    def create_bakery_example(self):
        self.clear_model()
        # All accounts: variable "Pao" (int), cannot go negative. Estoque starts with 100.
        pao_var = {"name": "Pao", "type": "int", "value": 0, "allow_negative": False}
        pao_estoque = {"name": "Pao", "type": "int", "value": 100, "allow_negative": False}
        baker = self.create_node(200, 200, name="Padeiro", variables=[pao_var.copy()])
        oven = self.create_node(450, 200, name="Forno", variables=[pao_var.copy()])
        counter = self.create_node(700, 200, name="Balcão", variables=[pao_var.copy()])
        stock = self.create_node(450, 400, name="Estoque", variables=[dict(pao_estoque)])
        # Transactions: Padeiro -> Padeiro (produzir), Padeiro -> Forno, Forno -> Balcão, Forno -> Estoque, Estoque -> Balcão, Balcão -> Balcão
        e0 = baker.connect_to(baker, variable_name="Pao", amount=1)
        e1 = baker.connect_to(oven, variable_name="Pao", amount=1)
        e2 = oven.connect_to(counter, variable_name="Pao", amount=1)
        e3 = oven.connect_to(stock, variable_name="Pao", amount=1)
        e4 = stock.connect_to(counter, variable_name="Pao", amount=1)
        e5 = counter.connect_to(counter, variable_name="Pao", amount=-1)
        self.edges.extend([e0, e1, e2, e3, e4, e5])
        self.log_message("Exemplo padaria criado: Padeiro, Forno, Balcão, Estoque (variável Pao, int); Padeiro produz Pao (transação recursiva)")


