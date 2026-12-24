import csv
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

import requests

API_URL = "https://api.vk.com/method/docs.getById"
API_VERSION = "5.199"
BATCH_SIZE = 20
MAX_RANGE = 5000  # safety cap per scan


class VKDocSearcher(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("VK Doc Searcher")
        self.geometry("900x650")
        self.minsize(760, 560)

        self.events = queue.Queue()
        self.results = []
        self.worker = None
        self.stop_event = threading.Event()

        self.token = tk.StringVar()
        self.owner_id = tk.StringVar(value="")
        self.start_id = tk.StringVar(value="")
        self.end_id = tk.StringVar(value="")
        self.delay = tk.StringVar(value="1.0")
        self.status = tk.StringVar(value="Готово. Укажите параметры поиска.")

        self._build_ui()
        self.after(150, self._poll_events)

    def _build_ui(self):
        outer = ttk.Frame(self, padding=14)
        outer.pack(fill="both", expand=True)

        ttk.Label(outer, text="VK Doc Searcher", font=("Segoe UI", 19, "bold")).pack(anchor="w")
        ttk.Label(
            outer,
            text="Поиск и проверка только тех документов, которые VK API возвращает вашему аккаунту.",
            foreground="#555"
        ).pack(anchor="w", pady=(0, 12))

        auth = ttk.LabelFrame(outer, text="Доступ к VK API", padding=10)
        auth.pack(fill="x", pady=(0, 10))
        ttk.Label(auth, text="Токен VK API:").grid(row=0, column=0, sticky="w")
        ttk.Entry(auth, textvariable=self.token, show="•", width=75).grid(
            row=0, column=1, sticky="ew", padx=8
        )
        auth.columnconfigure(1, weight=1)
        ttk.Label(
            auth,
            text="Токен используется только во время работы программы и не сохраняется в файл.",
            foreground="#666"
        ).grid(row=1, column=1, sticky="w", padx=8, pady=(5, 0))

        params = ttk.LabelFrame(outer, text="Параметры поиска", padding=10)
        params.pack(fill="x", pady=(0, 10))
        ttk.Label(params, text="ID пользователя:").grid(row=0, column=0, sticky="w")
        ttk.Entry(params, textvariable=self.owner_id, width=22).grid(row=0, column=1, sticky="w", padx=8)
        ttk.Label(params, text="ID документа ОТ:").grid(row=1, column=0, sticky="w", pady=5)
        ttk.Entry(params, textvariable=self.start_id, width=22).grid(row=1, column=1, sticky="w", padx=8, pady=5)
        ttk.Label(params, text="ID документа ДО:").grid(row=2, column=0, sticky="w")
        ttk.Entry(params, textvariable=self.end_id, width=22).grid(row=2, column=1, sticky="w", padx=8)
        ttk.Label(params, text="Пауза между запросами (сек.):").grid(row=0, column=2, sticky="w", padx=(20, 0))
        ttk.Entry(params, textvariable=self.delay, width=10).grid(row=0, column=3, sticky="w", padx=8)
        ttk.Label(params, text=f"Ограничение: не более {MAX_RANGE:,} ID за один запуск.").grid(
            row=1, column=2, columnspan=2, sticky="w", padx=(20, 0), pady=5
        )

        controls = ttk.Frame(outer)
        controls.pack(fill="x", pady=(0, 10))
        self.start_button = ttk.Button(controls, text="Искать документы в диапазоне", command=self.start_scan)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(controls, text="Остановить", command=self.stop_scan, state="disabled")
        self.stop_button.pack(side="left", padx=8)
        ttk.Button(controls, text="Сохранить CSV", command=self.save_csv).pack(side="left")
        ttk.Button(controls, text="Очистить", command=self.clear_results).pack(side="left", padx=8)

        self.progress = ttk.Progressbar(outer, mode="determinate")
        self.progress.pack(fill="x", pady=(0, 6))
        ttk.Label(outer, textvariable=self.status).pack(anchor="w", pady=(0, 8))

        frame = ttk.Frame(outer)
        frame.pack(fill="both", expand=True)
        columns = ("owner", "doc", "title", "ext", "size", "url")
        self.tree = ttk.Treeview(frame, columns=columns, show="headings")
        headings = {
            "owner": "ID владельца",
            "doc": "ID документа",
            "title": "Название",
            "ext": "Формат",
            "size": "Размер, байт",
            "url": "Ссылка VK",
        }
        widths = {"owner": 95, "doc": 105, "title": 220, "ext": 65, "size": 95, "url": 240}
        for col in columns:
            self.tree.heading(col, text=headings[col])
            self.tree.column(col, width=widths[col], anchor="w")
        yscroll = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        xscroll = ttk.Scrollbar(frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

        ttk.Label(
            outer,
            text=("Важно: программа не обходит приватность и не гарантирует обнаружение всех файлов. "
                  "Проверяйте только публичные/доступные вам документы и соблюдайте правила VK. "
                  "Диапазон ID может содержать много пропусков."),
            wraplength=850, foreground="#555"
        ).pack(anchor="w", pady=(10, 0))

    def start_scan(self):
        if self.worker and self.worker.is_alive():
            return
        token = self.token.get().strip()
        if not token:
            messagebox.showwarning("Нужен токен", "Введите токен VK API.")
            return
        try:
            owner = int(self.owner_id.get().strip())
            first = int(self.start_id.get().strip())
            last = int(self.end_id.get().strip())
            delay = float(self.delay.get().strip())
            if first < 1 or last < first:
                raise ValueError("Проверьте начальный и конечный ID.")
            if last - first + 1 > MAX_RANGE:
                raise ValueError(f"Диапазон слишком большой. Максимум — {MAX_RANGE} ID за запуск.")
            if delay < 0.5:
                raise ValueError("Пауза не должна быть меньше 0,5 секунды.")
        except ValueError as exc:
            messagebox.showerror("Параметры указаны неверно", str(exc))
            return

        self.stop_event.clear()
        self.progress["maximum"] = last - first + 1
        self.progress["value"] = 0
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.status.set("Запуск проверки…")
        self.worker = threading.Thread(
            target=self._scan_worker, args=(owner, first, last, delay, token), daemon=True
        )
        self.worker.start()

    def _scan_worker(self, owner, first, last, delay, token):
        checked = 0
        found = 0
        session = requests.Session()
        ids = list(range(first, last + 1))
        try:
            for offset in range(0, len(ids), BATCH_SIZE):
                if self.stop_event.is_set():
                    break
                batch = ids[offset:offset + BATCH_SIZE]
                doc_list = ",".join(f"{owner}_{doc_id}" for doc_id in batch)
                try:
                    response = session.post(
                        API_URL,
                        data={"docs": doc_list, "access_token": token, "v": API_VERSION},
                        timeout=30
                    )
                    data = response.json()
                except Exception as exc:
                    self.events.put(("error", f"Ошибка запроса: {exc}"))
                    break

                if "error" in data:
                    err = data["error"]
                    self.events.put(("error", f"VK API {err.get('error_code')}: {err.get('error_msg')}"))
                    break

                docs = data.get("response") or []
                for doc in docs:
                    doc_owner = doc.get("owner_id", owner)
                    doc_id = doc.get("id")
                    if doc_id is None:
                        continue
                    item = {
                        "owner_id": doc_owner,
                        "doc_id": doc_id,
                        "title": doc.get("title", ""),
                        "ext": doc.get("ext", ""),
                        "size": doc.get("size", ""),
                        "date": doc.get("date", ""),
                        "url": doc.get("url", ""),
                        "link": f"https://vk.com/doc{doc_owner}_{doc_id}",
                    }
                    found += 1
                    self.events.put(("found", item))

                checked += len(batch)
                self.events.put(("progress", checked, found, len(ids)))
                if offset + BATCH_SIZE < len(ids) and not self.stop_event.is_set():
                    time.sleep(delay)

        finally:
            session.close()
            self.events.put(("done", checked, found, self.stop_event.is_set()))

    def _poll_events(self):
        try:
            while True:
                event = self.events.get_nowait()
                kind = event[0]
                if kind == "found":
                    item = event[1]
                    self.results.append(item)
                    self.tree.insert("", "end", values=(
                        item["owner_id"], item["doc_id"], item["title"], item["ext"],
                        item["size"], item["link"]
                    ))
                elif kind == "progress":
                    _, checked, found, total = event
                    self.progress["value"] = checked
                    self.status.set(f"Проверено: {checked}/{total}. Найдено: {found}.")
                elif kind == "error":
                    self.status.set(event[1])
                elif kind == "done":
                    _, checked, found, stopped = event
                    self.start_button.configure(state="normal")
                    self.stop_button.configure(state="disabled")
                    suffix = "Остановлено пользователем." if stopped else "Проверка завершена."
                    self.status.set(f"{suffix} Проверено: {checked}. Найдено: {found}.")
        except queue.Empty:
            pass
        self.after(150, self._poll_events)

    def stop_scan(self):
        self.stop_event.set()
        self.status.set("Останавливаю после текущего запроса…")

    def clear_results(self):
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("Поиск выполняется", "Сначала остановите текущую проверку.")
            return
        self.results.clear()
        for row in self.tree.get_children():
            self.tree.delete(row)
        self.progress["value"] = 0
        self.status.set("Результаты очищены.")

    def save_csv(self):
        if not self.results:
            messagebox.showinfo("Нет результатов", "Сначала найдите хотя бы один доступный документ.")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV", "*.csv")],
            initialfile="vk_documents.csv"
        )
        if not path:
            return
        fields = ["owner_id", "doc_id", "title", "ext", "size", "date", "url", "link"]
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, fieldnames=fields)
                writer.writeheader()
                writer.writerows(self.results)
            messagebox.showinfo("Готово", f"Сохранено документов: {len(self.results)}\n{path}")
        except OSError as exc:
            messagebox.showerror("Ошибка", str(exc))


if __name__ == "__main__":
    VKDocSearcher().mainloop()
