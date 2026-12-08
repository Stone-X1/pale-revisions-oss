const {Plugin, ItemView, MarkdownView, TFile, Notice, editorInfoField} = require('obsidian');
const {EditorView} = require('@codemirror/view');
const fs = require('node:fs');
const path = require('node:path');
const {Recorder} = require('./runtime.cjs');
const {compareText} = require('./compare.cjs');
const {mountProject} = require('./project-ui.cjs');
const {randomUUID: operationUUID} = require('node:crypto');
const operationId = () => operationUUID().replaceAll('-', '');

const TYPE = 'pale-revisions-history';
const PROJECT = 'pale-revisions-project';

class HistoryView extends ItemView {
  constructor(leaf, recorder) {
    super(leaf);
    this.recorder = recorder;
  }

  getViewType() { return TYPE; }
  getDisplayText() { return 'PALE 编辑历史'; }
  getIcon() { return 'history'; }

  async onOpen() {
    const root = this.contentEl;
    root.replaceChildren();
    root.classList.add('pale-workspace');
    const el = (tag, parent, text, cls) => {
      const node = root.ownerDocument.createElement(tag);
      if (text) node.textContent = text;
      if (cls) node.className = cls;
      parent.append(node);
      return node;
    };
    const nav = el('aside', root, '', 'pale-nav');
    const pane = el('section', root, '', 'pale-reading');
    const streams = el('select', nav);
    streams.setAttribute('aria-label', '笔记与记录段');
    const refresh = el('button', nav, '刷新');
    const older = el('button', nav, '更早');
    const query = el('input', nav);
    query.placeholder = '查找历史文字或粘贴引用';
    query.setAttribute('aria-label', query.placeholder);
    const search = el('button', nav, '搜索');
    const pins = el('button', nav, '固定引用');
    const list = el('div', nav, '', 'pale-list');
    const heading = el('h3', pane, '版本预览');
    const hint = el('p', pane, '', 'pale-muted');
    hint.setAttribute('role', 'status');
    const copy = el('button', pane, '复制此版全文');
    const pin = el('button', pane, '固定并复制引用');
    const preview = el('button', pane, '预览恢复');
    const apply = el('button', pane, '确认恢复');
    const body = el('pre', pane, '', 'pale-diff');
    let rows = [], cursor = null, generation = 0, selected, restore, nextSearch;
    const request = message => this.recorder.request(message);
    const clear = () => {
      selected = restore = undefined;
      copy.disabled = preview.disabled = pin.disabled = true;
      apply.hidden = true;
      body.replaceChildren();
    };
    const showDiff = (before, after) => {
      const {runs, coarse} = compareText(before, after);
      body.replaceChildren();
      for (const run of runs) el('span', body, run.text, 'pale-' + run.kind);
      return coarse ? ' · 大段差异简化' : '';
    };

    const select = async (entry, seq) => {
      const ticket = ++generation;
      clear();
      heading.textContent = '版本 ' + seq;
      hint.textContent = '读取并校验正文…';
      try {
        const text = await request({op: 'read', stream: entry.stream, seq});
        const before = await request({op: 'previous', stream: entry.stream, seq});
        if (ticket !== generation) return;
        selected = {entry, text, seq};
        hint.textContent = (seq === 1 ? '观察起点' : '与上一保留版本比较') + showDiff(before, text);
        copy.disabled = pin.disabled = false;
        preview.disabled = Boolean(entry.deleted);
      } catch (error) {
        if (ticket === generation) hint.textContent = error.message;
      }
    };

    const load = async (reload, earlier = false) => {
      const ticket = ++generation;
      const previous = streams.value;
      nextSearch = undefined;
      clear();
      list.replaceChildren();
      older.disabled = true;
      hint.textContent = '读取历史…';
      try {
        if (reload) {
          const result = await request({op: 'list'});
          if (ticket !== generation) return;
          rows = result;
          streams.replaceChildren();
          for (const entry of rows) {
            const date = new Date(entry.time_ns / 1e6).toLocaleString();
            const label = entry.path + (entry.deleted ? '（已删除）' : '') + ' · ' + entry.reason + ' · ' + date;
            el('option', streams, label).value = entry.stream;
          }
          if (rows.some(entry => entry.stream === previous)) streams.value = previous;
        }
        const entry = rows.find(row => row.stream === streams.value);
        if (!entry) { hint.textContent = '编辑一篇测试笔记后刷新。'; return; }
        const page = await request({op: 'page', stream: entry.stream, before: earlier ? cursor : Number.MAX_SAFE_INTEGER});
        if (ticket !== generation) return;
        cursor = page.next;
        older.disabled = cursor === null;
        for (const [seq, stamp] of page.rows) {
          const button = el('button', list, '', 'pale-row');
          el('strong', button, '版本 ' + seq);
          el('small', button, new Date(stamp / 1e6).toLocaleTimeString());
          button.onclick = () => void select(entry, seq);
        }
        if (page.rows.length) void select(entry, page.rows[0][0]);
      } catch (error) {
        if (ticket === generation) hint.textContent = error.message;
      }
    };

    const target = async entry => {
      const records = await request({op: 'list'});
      const live = records.find(row => row.stream === entry.stream && !row.deleted);
      if (!live) throw Error('该记录段所属笔记已删除');
      const file = this.app.vault.getAbstractFileByPath(live.path);
      const views = this.app.workspace.getLeavesOfType('markdown')
        .map(leaf => leaf.view)
        .filter(view => view instanceof MarkdownView && view.file === file && view.getMode() === 'source');
      if (!file || views.length !== 1) throw Error('请在一个编辑视图中打开该笔记，再预览恢复');
      return {file, editor: views[0].editor};
    };

    copy.onclick = async () => {
      if (!selected) return;
      const ticket = generation;
      try {
        await root.ownerDocument.defaultView.navigator.clipboard.writeText(selected.text);
        if (ticket === generation) hint.textContent += ' · 已复制';
      } catch {
        if (ticket === generation) hint.textContent += ' · 复制失败';
      }
    };
    preview.onclick = async () => {
      const ticket = generation, version = selected;
      if (!version) return;
      restore = undefined;
      apply.hidden = true;
      try {
        const {file, editor} = await target(version.entry);
        if (ticket !== generation) return;
        const before = editor.getValue();
        restore = {file, editor, before, version};
        hint.textContent = '恢复预览 · 当前编辑器 → 所选历史' + showDiff(before, version.text);
        apply.hidden = false;
      } catch (error) {
        if (ticket === generation) hint.textContent = error.message;
      }
    };
    apply.onclick = async () => {
      const staged = restore, ticket = generation;
      if (!staged) return;
      restore = undefined;
      apply.hidden = true;
      try {
        const {file, editor} = await target(staged.version.entry);
        if (ticket !== generation) return;
        if (file !== staged.file || editor !== staged.editor || editor.getValue() !== staged.before) {
          throw Error('笔记或正文已变化，请重新预览');
        }
        const status = this.recorder.status();
        if (status.fatal || this.recorder.closing) throw Error('记录器已中断，请复制历史正文');
        editor.replaceRange(staged.version.text, {line: 0, ch: 0}, editor.offsetToPos(staged.before.length));
        hint.textContent = '已恢复到编辑器，可撤销';
      } catch (error) {
        if (ticket === generation) hint.textContent = error.message;
      }
    };
    pin.onclick = async () => {
      const version = selected, ticket = generation;
      if (!version) return;
      pin.disabled = true;
      try {
        const ref = await request({op: 'pin', id: operationId(), stream: version.entry.stream, seq: version.seq});
        await root.ownerDocument.defaultView.navigator.clipboard.writeText(ref.uri);
        if (ticket === generation) hint.textContent = '已固定并复制引用';
      } catch (error) {
        if (ticket === generation) hint.textContent = error.message;
      } finally {
        if (ticket === generation) pin.disabled = false;
      }
    };

    const results = async (ask, mode) => {
      const ticket = ++generation;
      clear();
      list.replaceChildren();
      older.disabled = true;
      nextSearch = undefined;
      hint.textContent = '读取历史…';
      try {
        const result = await request(ask);
        if (ticket !== generation) return;
        const entries = mode === 'search' ? result.rows : mode === 'resolve' ? [result] : result;
        hint.textContent = mode === 'search'
          ? '扫描 ' + result.scanned + ' 版 · 命中 ' + entries.length + ' 版' : entries.length + ' 条引用';
        for (const entry of entries) {
          const row = el('div', list);
          const name = (entry.name ?? entry.path) + ' · 版本 ' + entry.seq;
          el('button', row, name, 'pale-row').onclick = () => void select(
            rows.find(item => item.stream === entry.stream) ?? entry, entry.seq);
          if (mode === 'pins') {
            el('button', row, '取消固定').onclick = async () => {
              try {
                await request({op: 'unpin', id: entry.id});
                await results({op: 'pins'}, 'pins');
              } catch (error) { hint.textContent = error.message; }
            };
          }
        }
        if (mode === 'resolve' && entries.length) {
          const entry = entries[0];
          await select(rows.find(item => item.stream === entry.stream) ?? entry, entry.seq);
        }
        if (mode === 'search' && result.next !== null) {
          nextSearch = {...ask, after: result.next, through: result.through};
          older.disabled = false;
        }
      } catch (error) {
        if (ticket === generation) hint.textContent = error.message;
      }
    };
    search.onclick = () => {
      const value = query.value;
      if (value.trim().startsWith('pale-revisions:')) void results({op: 'resolve', uri: value.trim()}, 'resolve');
      else void results({op: 'search', query: value}, 'search');
    };
    query.onkeydown = event => { if (event.key === 'Enter') search.click(); };
    pins.onclick = () => void results({op: 'pins'}, 'pins');
    refresh.onclick = () => void load(true);
    streams.onchange = () => void load(false);
    older.onclick = () => nextSearch ? void results(nextSearch, 'search') : void load(false, true);
    this.dispose = () => { generation++; root.replaceChildren(); };
    await load(true);
  }

  async onClose() { this.dispose?.(); }
}

class ProjectView extends ItemView {
  constructor(leaf, plugin) {
    super(leaf);
    this.plugin = plugin;
  }

  getViewType() { return PROJECT; }
  getDisplayText() { return 'PALE 项目'; }
  getIcon() { return 'git-branch'; }
  async onOpen() { this.dispose = mountProject(this.contentEl, this.plugin); }
  async onClose() { this.dispose?.(); }
}

module.exports = class PaleRevisions extends Plugin {
  onload() {
    try {
      const vault = fs.realpathSync(this.app.vault.adapter.getBasePath());
      const installed = path.join(vault, this.manifest.dir);
      this.configPath = path.join(installed, 'installation.json');
      const config = JSON.parse(fs.readFileSync(this.configPath, 'utf8'));
      if (vault !== config.vault || !editorInfoField) throw Error('需要由安装器创建的独立测试 Vault');
      this.config = config;
      this.projectUI = this.loadData?.().then(data => data?.project ?? {}).catch(() => ({})) ?? Promise.resolve({});
      this.samples = new Map();
      this.bar = this.addStatusBarItem();
      this.bar.textContent = 'PALE · 启动中';
      this.recorder = new Recorder({
        python: config.python,
        script: path.join(installed, 'writer.py'),
        directory: path.join(installed, 'state'), vault,
        strict: note => this.isStrict(note),
        identity: state => {
          const file = state.field(editorInfoField, false)?.file;
          return file instanceof TFile && file.extension.toLowerCase() === 'md' && this.app.vault.getAbstractFileByPath(file.path) === file
            ? file : undefined;
        },
        report: status => this.renderStatus(status),
      });
      this.registerEditorExtension(EditorView.updateListener.of(update => this.recorder.update(update)));
      this.registerEvent(this.app.vault.on('rename', (file, oldPath) => {
        this.recorder.fileChange('rename', oldPath, file.path);
        this.cancelSample(file);
        this.scheduleSample(file);
      }));
      this.registerEvent(this.app.vault.on('delete', file => {
        this.cancelSample(file);
        this.recorder.fileChange('delete', file.path);
      }));
      for (const event of ['modify', 'create']) {
        this.registerEvent(this.app.vault.on(event, file => this.scheduleSample(file)));
      }
      if (this.app.workspace.on) {
        this.registerEvent(this.app.workspace.on('active-leaf-change', leaf => {
          if (leaf?.view instanceof MarkdownView) this.lastMarkdownLeaf = leaf;
        }));
        this.registerEvent(this.app.workspace.on('file-open', file => this.scheduleSample(file)));
      }
      this.app.workspace.onLayoutReady?.(() => {
        if (this.unloading) return;
        for (const leaf of this.app.workspace.getLeavesOfType('markdown')) this.scheduleSample(leaf.view.file);
      });
      const showProject = () => void this.openHistory(PROJECT).catch(error => new Notice(error.message));
      this.addCommand({id: 'project', name: '打开项目与维护', callback: showProject});
      this.addRibbonIcon('git-branch', 'PALE 项目', showProject);
      this.registerView(PROJECT, leaf => new ProjectView(leaf, this));
      this.registerView(TYPE, leaf => new HistoryView(leaf, this.recorder));
      const open = () => void this.openHistory().catch(error => new Notice(error.message));
      this.addRibbonIcon('history', 'PALE 编辑历史', open);
      this.addCommand({id: 'open-history', name: '打开编辑历史', callback: open});
    } catch (error) {
      void this.recorder?.close().catch(() => {});
      new Notice('PALE 启动失败 · ' + error.message);
    }
  }

  renderStatus(s) {
    if (!this.bar) return;
    const label = s.fatal ? '记录中断' : s.reconnecting ? '重新连接' : s.starting ? '启动中' : '记录中';
    const gap = s.gap || s.prior || s.historicalGaps ? ' · 有记录缺口' : '';
    this.bar.textContent = 'PALE · ' + label + ' · 已持久化 ' + s.confirmed + ' · 待确认 ' + s.pending
      + (s.sampled || s.pendingSamples ? ' · 磁盘 ' + s.sampled + '/' + (s.sampled + s.pendingSamples) : '') + gap;
    this.bar.title = [
      s.fatal, s.gap, s.prior ? '未完成关闭的旧会话 ' + s.prior : '',
      s.historicalGaps ? '已标记的观察中断 ' + s.historicalGaps : '',
      '未交付给编辑器的输入、插件启用前和停止后的编辑无法观察。',
    ].filter(Boolean).join('\n');
  }

  rememberProject(mode, draft) {
    if (!this.saveData) return;
    this.projectUI = this.projectUI.then(async previous => {
      const next = {mode, draft: draft ?? previous.draft};
      if (previous.mode !== next.mode || previous.draft !== next.draft) {
        await this.saveData({project: next}).catch(() => {});
      }
      return next;
    });
  }

  isStrict(note) {
    return (this.config.strict ?? ['']).some(rule => !rule || note === rule || (rule.endsWith('/') && note.startsWith(rule)));
  }

  async setPolicy(raw) {
    const strict = [...new Set(raw.split('\n').map(line => line.trim()).filter(Boolean))];
    if (strict.includes('/') && strict.length === 1) strict[0] = '';
    else if (strict.some(rule => rule.startsWith('/') || rule.includes('\\') ||
      rule.replace(/\/$/, '').split('/').some(part => !part || part === '.' || part === '..'))) {
      throw Error('请使用 Vault 内相对路径，目录规则以 / 结尾');
    }
    const config = {...this.config, strict};
    const temp = this.configPath + '.' + operationId();
    try {
      await fs.promises.writeFile(temp, JSON.stringify(config), {mode: 0o600, flag: 'wx'});
      await fs.promises.rename(temp, this.configPath);
    } finally {
      await fs.promises.rm(temp, {force: true});
    }
    this.config = config;
    this.recorder.heads = new WeakMap();
  }

  cancelSample(file) {
    clearTimeout(this.samples.get(file)?.timer);
    this.samples.delete(file);
  }

  scheduleSample(file) {
    if (this.unloading || !(file instanceof TFile) || file.extension.toLowerCase() !== 'md' || this.isStrict(file.path)) return;
    this.cancelSample(file);
    const row = {path: file.path};
    row.timer = setTimeout(() => void this.readSample(file, row), 600);
    this.samples.set(file, row);
  }

  async readSample(file, row) {
    try {
      const text = await this.app.vault.read(file);
      if (this.samples.get(file) === row && file.path === row.path && !this.isStrict(row.path) &&
          this.app.vault.getAbstractFileByPath(row.path) === file) {
        if (Buffer.byteLength(text, 'utf8') > 4 * 1024 * 1024) {
          this.recorder.observeGap('磁盘采样超过单篇 4 MiB 上限', file);
        } else {
          this.recorder.sample(file, text);
        }
      }
    } catch (error) {
      if (this.samples.get(file) === row) this.recorder.observeGap('磁盘采样读取失败', file);
    } finally {
      if (this.samples.get(file) === row) this.samples.delete(file);
    }
  }

  async openHistory(type = TYPE) {
    const workspace = this.app.workspace;
    const leaf = workspace.getLeavesOfType(type)[0] ?? workspace.getLeaf('tab');
    await leaf.setViewState({type, active: true});
    await workspace.revealLeaf(leaf);
  }

  onunload() {
    this.bar = null;
    this.unloading = true;
    const pending = [...(this.samples ?? [])].map(([file, row]) => {
      clearTimeout(row.timer);
      return this.readSample(file, row);
    });
    this.shutdown = pending.length
      ? Promise.allSettled(pending).then(() => this.recorder?.close()).catch(() => {})
      : this.recorder?.close().catch(() => {});
    this.app.workspace.detachLeavesOfType(TYPE);
    this.app.workspace.detachLeavesOfType(PROJECT);
  }
};
