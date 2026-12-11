// Installed inline with the Obsidian entry point.
function mountProject(root, plugin) {
  root.replaceChildren();
  root.classList.add('pale-workspace');
  const doc = root.ownerDocument;
  const el = (tag, parent, text = '') => {
    const node = doc.createElement(tag);
    node.textContent = text;
    parent.append(node);
    return node;
  };
  const nav = el('aside', root);
  nav.className = 'pale-nav';
  const main = el('section', root);
  main.className = 'pale-reading';
  const heading = el('h3', main, '项目与维护');
  const status = el('p', main);
  status.setAttribute('role', 'status');
  const body = el('div', main);
  let generation = 0, busy = false, closed = false;
  const request = message => plugin.recorder.request(message);
  const clipboard = text => doc.defaultView.navigator.clipboard.writeText(text);
  const button = (parent, text, action) => {
    const node = el('button', parent, text);
    node.onclick = async () => {
      if (busy || closed) return;
      const ticket = generation;
      busy = node.disabled = true;
      status.textContent = '处理中…';
      try {
        await action();
        if (ticket === generation && status.textContent === '处理中…') status.textContent = '';
      } catch (error) {
        if (ticket === generation) status.textContent = error.message;
      } finally {
        busy = node.disabled = false;
      }
    };
    return node;
  };
  const field = (parent, label, initial = '', tag = 'input') => {
    const container = el('label', parent, label + ' ');
    const input = el(tag, container);
    input.value = initial;
    return input;
  };
  const section = title => {
    generation++;
    heading.textContent = title;
    body.replaceChildren();
    status.textContent = '';
  };
  const note = text => { status.textContent = text; };
  const diff = (container, before, after) => {
    const pre = el('pre', container);
    pre.className = 'pale-diff';
    const {runs, coarse} = compareText(before ?? '', after);
    for (const run of runs) el('span', pre, run.text).className = 'pale-' + run.kind;
    if (coarse) el('p', container, '大段差异简化显示');
  };

  async function checkpoints() {
    section('项目快照');
    plugin.rememberProject('checkpoints');
    el('p', body, '快照保存已落盘的项目文件，并登记创建时已确认的编辑版本。');
    const name = field(body, '快照名称');
    button(body, '保存快照', async () => {
      await request({op: 'checkpoint', id: operationId(), name: name.value});
      await checkpoints();
      note('快照已保存。');
    });
    const ticket = generation;
    const rows = await request({op: 'checkpoints'});
    if (ticket !== generation) return;
    for (const row of rows) {
      const details = el('details', body);
      el('summary', details, row.name + ' · ' + new Date(row.time_ns / 1e6).toLocaleString());
      const label = field(details, '草案名称');
      button(details, '从此版另开草案', async () => {
        const draft = await request({op: 'make-draft', id: operationId(), checkpoint: row.id, name: label.value});
        await drafts(draft.id);
        note('草案已建立。' + draft.path);
      });
      button(details, '查看此快照中的链接关系', async () => {
        const edges = await request({op: 'graph', id: row.id});
        details.querySelector('ul')?.remove();
        const list = el('ul', details);
        for (const edge of edges) {
          const target = edge.status === 'resolved' ? edge.target : edge.status === 'ambiguous'
            ? '多个候选 ' + edge.candidates.join('、') : '未找到';
          el('li', list, edge.source + ' → [[' + edge.raw + ']] · ' + target +
             (edge.anchor !== null ? ' · 锚点待核实' : ''));
        }
        if (!edges.length) el('li', list, '没有可显示的 Wiki 链接');
      });
    }
  }

  async function drafts(chosen) {
    section('写作草案');
    plugin.rememberProject('drafts', chosen);
    el('p', body, '在独立窗口打开草案目录，或将该目录交给 Codex。编辑保存后，从这里准备审核。');
    const ticket = generation;
    const [{draft: remembered}, rows] = await Promise.all([plugin.projectUI, request({op: 'drafts'})]);
    if (ticket !== generation) return;
    for (const row of rows) {
      const details = el('details', body);
      details.open = row.id === (chosen ?? remembered ?? rows[0]?.id);
      el('summary', details, row.name);
      const pathText = el('p', details, row.path);
      pathText.className = 'pale-diff';
      button(details, '复制草案路径', async () => { await clipboard(row.path); note('已复制草案路径。'); });
      const proposals = await request({op: 'proposals', id: row.id});
      const decisions = await request({op: 'review-history', id: row.id});
      if (ticket !== generation) return;
      for (const proposal of proposals) {
        const count = decisions.filter(record => record.proposal === proposal.id && record.adopted).length;
        const label = '继续审核 · ' + new Date(proposal.time * 1000).toLocaleString()
          + ' · 已确认 ' + count + ' 次采用';
        button(details, label, async () => {
          const incoming = await request({op: 'proposal-changes', draft: row.id, proposal: proposal.id});
          plugin.rememberProject('drafts', row.id);
          review(row, {...incoming, id: proposal.id});
        });
      }
      const pending = decisions.filter(record => !record.adopted);
      if (pending.length) el('p', details, '有未确认的采用记录，请核对主稿后重新预览。');
      if (row.available) {
        button(details, '在 Finder 中打开', async () => {
          plugin.rememberProject('drafts', row.id);
          const error = await require('electron').shell.openPath(row.path);
          if (error) throw Error(error);
        });
        button(details, '从当前草案准备审核', async () => {
          plugin.rememberProject('drafts', row.id);
          const proposal = await request({op: 'proposal', id: operationId(), draft: row.id});
          review(row, proposal);
        });
      } else {
        button(details, '重新打开基础草案', async () => {
          await request({op: 'make-draft', id: row.id, checkpoint: row.checkpoint, name: row.name});
          await drafts();
        });
      }
    }
    if (!rows.length) el('p', body, '从一条项目快照建立草案。');
  }

  async function target(name) {
    const vault = plugin.app.vault;
    const file = vault.getAbstractFileByPath(name);
    if (file && !(file instanceof TFile)) throw Error('目标路径不是笔记');
    const matching = plugin.app.workspace.getLeavesOfType('markdown').map(leaf => leaf.view)
      .filter(view => file && view instanceof MarkdownView && view.file === file && view.getMode() === 'source');
    if (matching.length > 1) throw Error('请只保留主稿的一个编辑视图再审核');
    const editor = matching[0]?.editor;
    return {file, editor, current: editor ? editor.getValue() : file ? await vault.read(file) : null};
  }

  function review(draft, proposal) {
    section('审核草案 · ' + draft.name);
    button(body, '返回草案', drafts);
    el('p', body, '选择整篇改动或部分段落。打开的主稿以编辑器正文为准。');
    const list = el('div', body);
    const preview = el('div', body);
    if (!proposal.rows.length) el('p', list, '相对于草案起点没有变更。');
    const previewFile = async change => {
      const ticket = generation;
      preview.replaceChildren();
      const before = await target(change.path);
      const requestBase = {draft: draft.id, proposal: proposal.id, path: change.path,
                           current: before.current, editor: Boolean(before.editor)};
      const hunks = await request({op: 'review-hunks', draft: draft.id, proposal: proposal.id,
                                   path: change.path, editor: Boolean(before.editor)});
      if (ticket !== generation) return;
      el('h4', preview, change.path);
      const selectors = [];
      if (hunks.length > 1) {
        for (const [index, hunk] of hunks.entries()) {
          const row = el('details', preview);
          const header = el('summary', row, '改动 ' + (index + 1) + ' ');
          const selector = el('input', header);
          selector.type = 'checkbox';
          selector.checked = true;
          selector.setAttribute('aria-label', '采用改动 ' + (index + 1));
          selectors.push(selector);
          el('pre', row, hunk).className = 'pale-diff';
        }
      }
      const output = el('div', preview);
      const show = async () => {
        output.replaceChildren();
        const indices = selectors.flatMap((checkbox, index) => checkbox.checked ? [index] : []);
        const selection = !selectors.length || indices.length === selectors.length ? null : indices;
        const message = {...requestBase, selection};
        const result = await request({op: 'review-preview', ...message});
        if (ticket !== generation) return;
        if (result.conflict) { el('p', output, result.conflict); return; }
        if (result.before === result.after) { el('p', output, '主稿已包含这项改动。'); return; }
        diff(output, result.before, result.after);
        button(output, '取消预览', async () => preview.replaceChildren());
        button(output, '采用到主稿', async () => {
          if (selectors.some((checkbox, index) => checkbox.checked !== indices.includes(index))) {
            throw Error('选择已变化，请重新预览');
          }
          const validate = async () => {
            const fresh = await target(change.path);
            if (before.file !== fresh.file || before.editor !== fresh.editor || before.current !== fresh.current) {
              throw Error('主稿已变化，请重新预览');
            }
            if (ticket !== generation || plugin.recorder.status().fatal || plugin.recorder.closing) {
              throw Error('当前无法确认采用，请重新打开项目面板');
            }
            return fresh;
          };
          await validate();
          const id = operationId();
          await request({op: 'review-prepare', ...message, id, expected: result.after});
          const current = await validate();
          const vault = plugin.app.vault;
          if (current.editor) {
            if (current.editor.getValue() !== before.current) throw Error('正文已变化，请重新预览');
            current.editor.replaceRange(result.after, {line: 0, ch: 0}, current.editor.offsetToPos(before.current.length));
          } else if (current.file) {
            await vault.process(current.file, value => {
              if (value !== before.current || vault.getAbstractFileByPath(change.path) !== current.file) {
                throw Error('正文已变化，请重新预览');
              }
              return result.after;
            });
          } else {
            const parts = change.path.split('/');
            parts.pop();
            for (let count = 1; count <= parts.length; count++) {
              const folder = parts.slice(0, count).join('/');
              if (!vault.getAbstractFileByPath(folder)) await vault.createFolder(folder);
            }
            if (ticket !== generation || vault.getAbstractFileByPath(change.path)) throw Error('主稿路径已变化');
            await vault.create(change.path, result.after);
          }
          await request({op: 'review-adopted', id});
          preview.replaceChildren();
          note(current.editor ? '已采用到编辑器，可撤销。' : '已采用并保存主稿。');
        });
      };
      if (selectors.length) button(preview, '预览所选段落', show);
      await show();
    };
    for (const change of proposal.rows) {
      const label = ({M: '修改', A: '新增', D: '删除'})[change.kind] ?? change.kind;
      const row = el('p', list);
      if (change.path.toLowerCase().endsWith('.md')) button(row, label + ' · ' + change.path, () => previewFile(change));
      else el('span', row, label + ' · ' + change.path);
    }
  }

  async function maintenance() {
    section('记录与维护');
    plugin.rememberProject('maintenance');
    el('p', body, '重点路径逐笔记录。其余笔记在保存后采样。目录规则以 / 结尾，每行一条。单独一行 / 表示整个 Vault。');
    const strict = field(body, '重点路径', (plugin.config.strict ?? ['']).map(rule => rule || '/').join('\n'), 'textarea');
    button(body, '保存记录策略', async () => { await plugin.setPolicy(strict.value); note('已保存记录策略。'); });
    el('h4', body, '清理普通历史');
    const days = field(body, '保留天数', '30');
    days.type = 'number';
    const planBox = el('div', body);
    button(body, '预览清理', async () => {
      const plan = await request({op: 'clean-plan', days: Number(days.value)});
      planBox.replaceChildren();
      el('p', planBox, '将清理 ' + plan.count + ' 个过期磁盘采样版本。最新版本、固定引用和快照保护的版本会保留。');
      if (!plan.count) return;
      button(planBox, '确认清理', async () => {
        const result = await request({op: 'clean', id: operationId(), ...plan});
        planBox.replaceChildren();
        note('已清理 ' + result.removed + ' 版。' + (result.compaction ?? ''));
      });
      button(planBox, '取消', async () => planBox.replaceChildren());
    });
    el('h4', body, '独立备份');
    el('p', body, '将当前磁盘文件、Git 引用及 SQLite 一致副本保存到 Vault 旁。');
    button(body, '创建备份', async () => {
      const path = await request({op: 'backup', id: operationId()});
      const box = el('div', body);
      el('p', box, path);
      button(box, '复制备份路径', () => clipboard(path));
      note('备份已创建。');
    });
  }

  for (const [label, action] of [['项目快照', checkpoints], ['写作草案', drafts], ['记录与维护', maintenance],
    ['返回主稿', async () => {
      const leaves = plugin.app.workspace.getLeavesOfType('markdown');
      const leaf = leaves.includes(plugin.lastMarkdownLeaf) ? plugin.lastMarkdownLeaf : leaves[0];
      if (leaf) await plugin.app.workspace.revealLeaf(leaf);
      else note('请从文件列表打开主稿。');
    }]]) button(nav, label, action).className = 'pale-row';
  void plugin.projectUI.then(({mode, draft}) => {
    if (closed || generation !== 0) return;
    if (mode === 'drafts') return drafts(draft);
    if (mode === 'maintenance') return maintenance();
    return checkpoints();
  }).catch(error => note(error.message));
  return () => { closed = true; generation++; root.replaceChildren(); };
}

module.exports = {mountProject};
