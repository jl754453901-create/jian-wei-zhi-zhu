"""Local GUI query tool for the 见微知著 Neo4j database.

Uses Tkinter (built into Python) and the Neo4j Python driver.  It does not
hard-code a password: set NEO4J_PASSWORD or enter it in the password field.
"""
from __future__ import annotations

import json
import os
import subprocess
import tkinter as tk
from tkinter import messagebox, ttk

from neo4j import GraphDatabase


INDUSTRY_TREE = """
    MATCH (i:行业)-[:包含分类]->(g:行业分类)
    OPTIONAL MATCH (g)-[:包含公司]->(c:公司)
    RETURN coalesce(i.名称, '家电行业') AS industry, coalesce(i.名称, '家电') AS industry_key,
           g.名称 AS category_key, g.名称 AS category, c.证券代码 AS code, c.名称 AS company
    ORDER BY g.名称, c.证券代码
"""
DATA_PAGE_SIZE = 100
TREE_PAGE_SIZE = 80
COMPANY_METRICS = """
    MATCH (:公司 {证券代码:$code})-[:披露]->(v:数据点)-[:属于指标]->(m:指标定义)
    RETURN DISTINCT m.唯一键 AS key, m.名称 AS name, coalesce(m.分类,'其他') AS title,
           v.单位 AS unit, v.口径 AS kind, '' AS header
    ORDER BY name, kind
    SKIP $offset LIMIT $limit
"""
METRIC_YEARS = """
    MATCH (:公司 {证券代码:$code})-[:披露]->(v:数据点)-[:属于指标]->(m:指标定义 {唯一键:$metric})
    RETURN DISTINCT toString(v.年份) AS key, v.年份 AS year
    ORDER BY year DESC
"""
VALUE_COLUMNS = """
    RETURN v.年份 AS 来源年报, v.年份 AS 数据年份,
           v.表格标题 AS 表格, v.行项目 AS 行项目, v.列项目 AS 列项目,
           v.口径 AS 数值类别, v.数值 AS 数值, v.单位 AS 单位, v.年份依据 AS 对比基期,
           v.PDF页序 AS PDF页序, v.来源文件 AS 来源文件, v.单元格坐标 AS 核验状态
    ORDER BY v.年份 DESC, v.PDF页序
    SKIP $offset LIMIT $limit
"""
METRIC_YEAR_VALUES = """
    MATCH (:公司 {证券代码:$code})-[:披露]->(v:数据点)-[:属于指标]->(m:指标定义 {唯一键:$metric})
    WHERE ($year IS NULL OR v.年份=$year)
""" + VALUE_COLUMNS
CORRECTED_VALUES = """
    MATCH (c:公司 {证券代码:$code})-[:披露]->(v:数据点)
    WHERE ($year IS NULL OR v.年份=$year)
      AND ($word='' OR v.行项目 CONTAINS $word OR v.列项目 CONTAINS $word
                   OR v.表格标题 CONTAINS $word)
""" + VALUE_COLUMNS
EXAMPLE_QUERY = """
MATCH (c:公司 {证券代码:'000333'})-[:披露]->(v:数据点)-[:属于指标]->(m:指标定义)
WHERE m.名称='营业收入' AND v.年份 IN [2021,2022,2023,2024,2025] AND v.口径='合并'
RETURN m.名称 AS 指标, v.年份 AS 数据年份, v.列项目 AS 列项目, v.数值 AS 数值,
       v.单位 AS 单位, v.口径 AS 数值类别, v.年份 AS 来源年报, v.PDF页序 AS PDF页序,
       v.来源文件 AS 来源文件, v.行项目 AS 行项目, v.年份依据 AS 年份依据,
       v.单元格坐标 AS 单元格坐标
ORDER BY v.年份 DESC
""".strip()


def fill_industry_tree(tree, rows):
    nodes = {}
    company_codes = {}

    def add(parent, kind, key, title, *, expanded=False):
        address = (parent, kind, key)
        if address not in nodes:
            nodes[address] = tree.insert(parent, 'end', text=title, open=expanded)
        return nodes[address]

    for row in rows:
        industry = add('', 'industry', row['industry_key'], row['industry'], expanded=True)
        category = add(industry, 'category', row['category_key'], row['category'])
        if row['code']:
            company = add(category, 'company', row['code'], f"{row['company']}  {row['code']}")
            company_codes[company] = row['code']
    return company_codes


def metric_caption(row):
    name = row['name'] or '未命名指标'
    detail = ' · '.join(dict.fromkeys(
        value for value in (row['title'], row['header'], row['kind'], row['unit'])
        if value and value != name
    ))
    return f'{name}（{detail}）' if detail else name


class IndustryBrowser:
    def __init__(self, app, window, frame, tree, rows):
        self.app = app
        self.window = window
        self.tree = tree
        self.companies = fill_industry_tree(tree, rows)
        self.metrics = {}
        self.years = {}
        self.more_pages = {}
        self.placeholders = {}
        for item in self.companies:
            self.add_placeholder(item)
        self.open_button = ttk.Button(frame, text='查看所选数据', state='disabled', command=self.open_selected)
        self.open_button.grid(row=1, column=0, sticky='w', pady=(8, 0))
        tree.bind('<<TreeviewOpen>>', self.expand)
        tree.bind('<<TreeviewSelect>>', self.update_button)
        tree.bind('<Double-1>', self.double_click)
        tree.bind('<Return>', self.open_selected)

    def add_placeholder(self, item):
        self.placeholders[item] = self.tree.insert(item, 'end', text='展开后查询')

    def clear_placeholder(self, item):
        child = self.placeholders.pop(item, None)
        if child:
            self.tree.delete(child)

    def load_company(self, item, offset, more_item=None):
        code = self.companies[item]
        rows = self.app.run(COMPANY_METRICS, {
            'code': code, 'offset': offset, 'limit': TREE_PAGE_SIZE + 1,
        })
        self.clear_placeholder(item)
        if more_item is not None:
            self.tree.delete(more_item)
            self.more_pages.pop(more_item, None)
        for row in rows[:TREE_PAGE_SIZE]:
            metric_item = self.tree.insert(item, 'end', text=metric_caption(row))
            self.metrics[metric_item] = (code, row['key'])
            self.add_placeholder(metric_item)
        if len(rows) > TREE_PAGE_SIZE:
            more = self.tree.insert(item, 'end', text='查看更多指标…')
            self.more_pages[more] = (item, offset + TREE_PAGE_SIZE)
            self.tree.see(more)
        elif not rows and not offset:
            self.tree.insert(item, 'end', text='该公司暂无已入库指标')

    def load_metric(self, item):
        code, metric = self.metrics[item]
        rows = self.app.run(METRIC_YEARS, {'code': code, 'metric': metric})
        self.clear_placeholder(item)
        for row in rows:
            year = f"{row['year']} 年" if row['year'] is not None else '数据年份未识别'
            year_item = self.tree.insert(item, 'end', text=year)
            self.years[year_item] = (code, metric, row['key'])
        if not rows:
            self.tree.insert(item, 'end', text='该指标暂无年份记录')

    def expand(self, _event=None):
        item = self.tree.focus()
        if item not in self.placeholders:
            return
        try:
            if item in self.companies:
                self.load_company(item, 0)
            elif item in self.metrics:
                self.load_metric(item)
        except Exception as exc:
            messagebox.showerror('图谱查询失败', str(exc), parent=self.window)

    def update_button(self, _event=None):
        item = self.tree.focus()
        if item in self.more_pages:
            label, state = '查看更多指标', 'normal'
        elif item in self.years:
            label, state = '查看所选年份数值', 'normal'
        else:
            label = '查看所选公司数据'
            state = 'normal' if item in self.companies else 'disabled'
        self.open_button.configure(text=label, state=state)

    def double_click(self, event):
        # The normal tree binding handles expanding company and metric rows.
        item = self.tree.identify_row(event.y)
        if item in self.more_pages or item in self.years:
            self.open_selected(item)
            return 'break'
        return None

    def open_selected(self, item=None):
        if not isinstance(item, str):
            item = self.tree.focus()
        if item in self.more_pages:
            parent, offset = self.more_pages[item]
            try:
                self.load_company(parent, offset, item)
            except Exception as exc:
                messagebox.showerror('指标查询失败', str(exc), parent=self.window)
            return
        if item in self.years:
            code, metric, metric_year = self.years[item]
            self.app.code.set(code)
            self.app.show_page({'code': code, 'metric': metric, 'metric_year': metric_year}, 0,
                               query=METRIC_YEAR_VALUES)
        elif item in self.companies:
            self.app.code.set(self.companies[item])
            self.app.corrected_values()
        else:
            return
        self.app.root.lift()
        self.app.output.focus_set()


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title('见微知著｜Neo4j 本地知识图谱查询工具')
        root.geometry('1180x760')
        self.driver = None
        self.page_params = None
        self.page_offset = 0
        self.page_query = CORRECTED_VALUES
        self._build()
        self.root.after(300, self.connect)

    def _build(self):
        top = ttk.Frame(self.root, padding=10); top.pack(fill='x')
        ttk.Label(top, text='连接地址').grid(row=0, column=0, sticky='w')
        self.uri = tk.StringVar(value='bolt://127.0.0.1:7687')
        ttk.Entry(top, textvariable=self.uri, width=28).grid(row=0, column=1, padx=5)
        ttk.Label(top, text='用户名').grid(row=0, column=2, sticky='w')
        self.user = tk.StringVar(value='neo4j')
        ttk.Entry(top, textvariable=self.user, width=12).grid(row=0, column=3, padx=5)
        ttk.Label(top, text='密码').grid(row=0, column=4, sticky='w')
        self.password = tk.StringVar(value=os.environ.get('NEO4J_PASSWORD', ''))
        ttk.Entry(top, textvariable=self.password, show='*', width=20).grid(row=0, column=5, padx=5)
        ttk.Button(top, text='连接数据库', command=self.connect).grid(row=0, column=6, padx=5)
        self.status = tk.StringVar(value='未连接')
        ttk.Label(top, textvariable=self.status).grid(row=0, column=7, padx=10)

        filters = ttk.LabelFrame(self.root, text='快捷查询', padding=8); filters.pack(fill='x', padx=10, pady=4)
        ttk.Label(filters, text='证券代码').grid(row=0, column=0)
        self.code = tk.StringVar(value='000333')
        ttk.Entry(filters, textvariable=self.code, width=12).grid(row=0, column=1, padx=5)
        ttk.Label(filters, text='数据年份（可空）').grid(row=0, column=2)
        self.year = tk.StringVar()
        ttk.Entry(filters, textvariable=self.year, width=10).grid(row=0, column=3, padx=5)
        ttk.Label(filters, text='关键词（可空）').grid(row=0, column=4)
        self.keyword = tk.StringVar()
        ttk.Entry(filters, textvariable=self.keyword, width=18).grid(row=0, column=5, padx=5)
        ttk.Button(filters, text='校正后表格数据', command=self.corrected_values).grid(
            row=0, column=6, padx=5)
        ttk.Button(filters, text='行业总图', command=self.industry_graph).grid(
            row=0, column=7, padx=5)
        ttk.Button(filters, text='打开 Neo4j Browser', command=self.open_browser).grid(row=0, column=8, padx=5)

        custom = ttk.LabelFrame(self.root, text='自定义 Cypher（可以自己写查询）', padding=8); custom.pack(fill='x', padx=10, pady=4)
        self.cypher = tk.Text(custom, height=6, wrap='none')
        self.cypher.pack(side='left', fill='both', expand=True)
        self.cypher.insert('1.0', EXAMPLE_QUERY)
        ttk.Button(custom, text='执行 Cypher', command=self.run_custom).pack(side='right', padx=8, fill='y')

        result_frame = ttk.LabelFrame(self.root, text='查询结果', padding=8); result_frame.pack(fill='both', expand=True, padx=10, pady=4)
        pager = ttk.Frame(result_frame)
        pager.pack(side='bottom', fill='x', pady=(5, 0))
        self.previous_page = ttk.Button(pager, text='上一页', state='disabled',
                                        command=lambda: self.change_page(-1))
        self.previous_page.pack(side='left')
        self.next_page = ttk.Button(pager, text='下一页', state='disabled',
                                    command=lambda: self.change_page(1))
        self.next_page.pack(side='left', padx=5)
        self.page_status = ttk.Label(pager)
        self.page_status.pack(side='left')
        self.output = tk.Text(result_frame, wrap='none', font=('Consolas', 10))
        self.output.pack(side='left', fill='both', expand=True)
        scroll = ttk.Scrollbar(result_frame, orient='vertical', command=self.output.yview); scroll.pack(side='right', fill='y')
        self.output.configure(yscrollcommand=scroll.set)

    def connect(self):
        if self.driver:
            self.driver.close()
            self.driver = None
        driver = None
        try:
            driver = GraphDatabase.driver(self.uri.get().strip(), auth=(self.user.get().strip(), self.password.get()))
            with driver.session(database=os.environ.get('NEO4J_DATABASE', 'neo4j')) as s:
                row = s.run("MATCH (n) WITH count(n) AS nodes "
                            "MATCH ()-[r]->() RETURN nodes, count(r) AS rels").single()
            self.driver = driver
            nodes, rels = int(row['nodes']), int(row['rels'])
            self.status.set(f'已连接 · {nodes:,} 节点 / {rels:,} 关系')
            self.write(f'连接成功：{nodes:,} 个节点、{rels:,} 条关系。'
                       '可以点「快捷查询」，或在下方写自己的 Cypher。')
        except Exception as exc:
            if driver:
                driver.close()
            self.status.set('连接失败')
            messagebox.showerror('连接失败', str(exc))

    def run(self, query, params=None):
        if not self.driver: self.connect()
        if not self.driver: return []
        with self.driver.session(database=os.environ.get('NEO4J_DATABASE', 'neo4j')) as s:
            return [dict(r) for r in s.run(query, params or {})]

    def write(self, value):
        self.page_params = None
        self.previous_page.configure(state='disabled')
        self.next_page.configure(state='disabled')
        self.page_status.configure(text='')
        self.output.delete('1.0', 'end')
        self.output.insert('1.0', value if isinstance(value, str) else
                           json.dumps(value, ensure_ascii=False, indent=2, default=str))

    def industry_graph(self):
        try:
            rows = self.run(INDUSTRY_TREE)
        except Exception as exc:
            messagebox.showerror('行业总图查询失败', str(exc), parent=self.root)
            return
        if not self.driver:
            return
        if not rows:
            messagebox.showinfo('行业总图', 'Neo4j 暂无家电行业分类。', parent=self.root)
            return

        window = tk.Toplevel(self.root)
        window.title('见微知著｜行业总图')
        window.geometry('850x590')
        window.minsize(560, 360)
        frame = ttk.Frame(window, padding=10)
        frame.pack(fill='both', expand=True)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        tree = ttk.Treeview(frame, show='tree', selectmode='browse')
        tree.grid(row=0, column=0, sticky='nsew')
        scrollbar = ttk.Scrollbar(frame, orient='vertical', command=tree.yview)
        scrollbar.grid(row=0, column=1, sticky='ns')
        tree.configure(yscrollcommand=scrollbar.set)
        IndustryBrowser(self, window, frame, tree, rows)
        tree.focus_set()

    def corrected_values(self):
        code = self.code.get().strip()
        year = self.year.get().strip()
        if len(code) != 6 or not code.isascii() or not code.isdigit():
            self.write('请输入六位证券代码。')
            return
        if year and (len(year) != 4 or not year.isascii() or not year.isdigit()):
            self.write('请填写四位数据年份。留空可查询各年。')
            return
        self.show_page({'code': code, 'year': int(year) if year else None,
                        'word': self.keyword.get().strip()}, 0)

    def change_page(self, step):
        if self.page_params is not None:
            self.show_page(self.page_params, max(0, self.page_offset + step * DATA_PAGE_SIZE),
                           query=self.page_query)

    def show_page(self, params, offset, *, query=CORRECTED_VALUES):
        try:
            rows = self.run(query, {
                **params, 'offset': offset, 'limit': DATA_PAGE_SIZE + 1,
            })
        except Exception as exc:
            messagebox.showerror('表格数据查询失败', str(exc), parent=self.root)
            return
        if not rows:
            if self.driver:
                self.write('没有符合条件的表格记录。请检查公司代码、数据年份或关键词。')
            return
        self.write(rows[:DATA_PAGE_SIZE])
        self.page_params = params
        self.page_offset = offset
        self.page_query = query
        self.previous_page.configure(state='normal' if offset else 'disabled')
        self.next_page.configure(state='normal' if len(rows) > DATA_PAGE_SIZE else 'disabled')
        self.page_status.configure(text=f"第 {offset // DATA_PAGE_SIZE + 1} 页 · {params['code']}")

    def run_custom(self):
        try: self.write(self.run(self.cypher.get('1.0', 'end').strip()))
        except Exception as exc: messagebox.showerror('Cypher 执行失败', str(exc))

    def open_browser(self):
        subprocess.Popen(['cmd', '/c', 'start', '', 'http://localhost:7474/browser/'], shell=False)


if __name__ == '__main__':
    root = tk.Tk(); App(root); root.mainloop()
