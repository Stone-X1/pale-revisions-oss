const {spawn} = require('node:child_process');
const {randomUUID} = require('node:crypto');
const {createInterface} = require('node:readline');
const {performance} = require('node:perf_hooks');

class WriterProcess {
  constructor(python, script, directory, run, vault, onExit) {
    this.child = spawn(python, ['-B', script, directory, run, ...(vault ? [vault] : [])], {stdio: ['pipe', 'pipe', 'pipe']});
    this.child.stderr.resume();
    this.ready = this.receive();
    this.done = new Promise(resolve => {
      this.child.once('close', () => {
        this.ended = true;
        this.waiter?.reject(Error('历史进程已退出'));
        onExit();
        resolve();
      });
    });
    const fail = error => this.waiter?.reject(error);
    this.child.on('error', fail);
    this.child.stdin.on('error', fail);
    createInterface({input: this.child.stdout}).on('line', line => {
      try {
        this.waiter?.resolve(JSON.parse(line));
      } catch (error) {
        fail(error);
      }
    });
  }

  receive(timeout = 15000) {
    if (this.ended) return Promise.reject(Error('历史进程已退出'));
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.child.kill('SIGKILL');
        reject(Error('历史进程响应超时'));
      }, timeout);
      this.waiter = {
        resolve: value => { clearTimeout(timer); resolve(value); },
        reject: error => { clearTimeout(timer); reject(error); },
      };
    });
  }

  async request(encoded, timeout) {
    const response = this.receive(timeout);
    this.child.stdin.write(encoded + '\n');
    return response;
  }

  async stop(force = false) {
    if (force) this.child.kill('SIGKILL');
    else this.child.stdin.end();
    await this.done;
  }
}

class Recorder {
  constructor({python, script, directory, vault, identity, strict = () => true, report = () => {}}) {
    Object.assign(this, {python, script, directory, vault, identity, strict, report});
    this.run = randomUUID();
    this.heads = new WeakMap();
    this.seen = new WeakSet();
    this.queue = [];
    this.sampled = 0;
    this.samples = 0;
    this.bytes = 0;
    this.accepted = 0;
    this.confirmed = 0;
    this.peak = 0;
    this.starting = true;
    this.schedule();
  }

  status() {
    return {
      accepted: this.accepted, confirmed: this.confirmed, sampled: this.sampled,
      pendingSamples: this.samples - this.sampled,
      pending: this.accepted - this.confirmed,
      prior: this.prior ?? 0, historicalGaps: this.historicalGaps ?? 0,
      gap: this.gap, fatal: this.fatal, starting: this.starting,
      reconnecting: this.reconnecting, peak: this.peak,
    };
  }

  schedule() {
    if (this.scheduled || this.working || this.closed) return;
    this.scheduled = true;
    setImmediate(() => {
      this.scheduled = false;
      void this.pump();
    });
  }

  enqueue(message, {size = 0, edits = 0, internal = false} = {}) {
    const reading = ['list', 'page', 'read', 'previous', 'search', 'pins', 'resolve', 'checkpoints', 'drafts', 'graph'].includes(message.op);
    if ((this.fatal && !reading) || (this.closing && !internal)) throw Error(this.fatal || '历史正在关闭');
    if (!internal && (this.queue.length >= 1024 || this.bytes + size > 32 * 1024 * 1024)) {
      if (reading) throw Error('历史队列繁忙，请稍后刷新');
      this.fatal = '记录中断：待写队列已满，编辑可能缺失';
      this.schedule();
      throw Error(this.fatal);
    }
    this.bytes += size;
    this.accepted += edits;
    if (message.op === 'sample') this.samples++;
    this.peak = Math.max(this.peak, this.accepted - this.confirmed);
    const job = new Promise((resolve, reject) => {
      this.queue.push({message, size, edits, resolve, reject, at: performance.now()});
    });
    this.schedule();
    return job;
  }

  submit(message, options) {
    try {
      this.enqueue(message, options).catch(() => {});
    } catch (error) {
      this.fatal ??= error.message;
      this.schedule();
    }
  }

  request(message) {
    const size = ['sample', 'review-preview', 'review-prepare'].includes(message.op)
      ? ((message.text?.length ?? 0) + (message.current?.length ?? 0) + (message.expected?.length ?? 0)) * 6 : 0;
    return this.enqueue(message, {size});
  }

  sample(file, text) {
    if (!this.closing && !this.fatal) {
      this.submit({op: 'sample', path: file.path, text, id: randomUUID()}, {size: text.length * 6});
    }
  }

  observeGap(reason, ...files) {
    for (const file of files) if (file) this.heads.delete(file);
    this.gap = reason;
    // One durable marker per distinct consecutive reason. The editor can recover
    // coverage with a new baseline on its next attributable transaction.
    if (reason !== this.lastGap) {
      this.lastGap = reason;
      this.submit({op: 'gap', id: randomUUID(), reason});
    }
  }

  update(update) {
    if (this.closing || this.fatal) return;
    try {
      let group;
      const flush = () => {
        if (!group) return;
        this.submit(group.message, group);
        group = undefined;
      };
      for (const tr of update.transactions) {
        if (!tr.docChanged || this.seen.has(tr)) continue;
        this.seen.add(tr);
        const before = this.identity(tr.startState);
        const after = this.identity(tr.state);
        if (!before || before !== after) {
          flush();
          this.observeGap('编辑缺少稳定的 Markdown 文档身份', before, after);
          if (!before && !after) this.heads = new WeakMap();
          continue;
        }
        if (!this.strict(before.path)) {
          this.heads.delete(before);
          continue;
        }
        let file = this.heads.get(before);
        if (!file) {
          file = {latest: undefined, views: new WeakMap()};
          this.heads.set(before, file);
        }
        const base = tr.startState.doc;
        const matches = head => head && (head.doc === base || head.doc.eq(base));
        const local = file.views.get(update.view);
        let head = matches(local) ? local : matches(file.latest) ? file.latest : undefined;
        if (!head) {
          flush();
          const stream = randomUUID();
          const reason = file.latest ? '视图起点不同' : '观察起点';
          head = {stream, seq: 1};
          group = {message: {op: 'capture', stream, path: before.path, reason, start: 1,
                            packets: [{text: base}]}, size: base.length * 6, edits: 0};
        }
        if (group && (group.message.stream !== head.stream || group.message.packets.length === 128)) flush();
        group ??= {message: {op: 'capture', stream: head.stream, start: head.seq + 1, packets: []},
                   size: 0, edits: 0};
        const changes = [];
        tr.changes.iterChanges((from, to, _fromB, _toB, insert) => {
          changes.push({from, to, insert: insert.toString()});
          group.size += insert.length * 6 + 64;
        });
        group.message.packets.push({changes});
        group.edits++;
        head.seq++;
        head.doc = tr.newDoc;
        file.latest = head;
        if (update.view) file.views.set(update.view, head);
      }
      flush();
    } catch (error) {
      this.fatal ??= '捕获中断：' + error.message;
      this.schedule();
    }
  }

  fileChange(op, path, target) {
    if (!this.closing && !this.fatal) this.submit({op, path, target, id: randomUUID()});
  }

  async connect() {
    const process = new WriterProcess(this.python, this.script, this.directory, this.run, this.vault, () => this.schedule());
    this.writer = process;
    const ready = await process.ready;
    if (!ready.ready) throw Error('历史进程未就绪');
    this.prior = ready.unclean;
    this.historicalGaps = ready.gaps;
    this.starting = false;
    return process;
  }

  async exchange(encoded, timeout) {
    for (let attempt = 0; ; attempt++) {
      try {
        const writer = this.writer && !this.writer.ended ? this.writer : await this.connect();
        const response = encoded ? await writer.request(encoded, timeout) : {};
        this.reconnecting = false;
        return response;
      } catch (error) {
        await this.writer?.stop(true);
        this.writer = undefined;
        if (attempt >= 2) throw error;
        this.reconnecting = true;
        this.report(this.status());
        await new Promise(resolve => setTimeout(resolve, 100 * (attempt + 1)));
      }
    }
  }

  async pump() {
    this.working = true;
    try {
      this.report(this.status());
      await this.exchange();
      while (this.queue.length) {
        const job = this.queue[0];
        const {message} = job;
        if (message.op === 'capture' && message.start === 1) {
          message.packets[0].text = message.packets[0].text.toString();
        }
        const encoded = JSON.stringify(message);
        const timeout = ['capture', 'sample', 'list', 'page', 'read', 'previous', 'gap', 'rename', 'delete', 'finish']
          .includes(message.op) ? 15000 : 180000;
        const response = await this.exchange(encoded, timeout);
        if (response.error && ['capture', 'sample', 'gap', 'delete', 'rename', 'finish'].includes(message.op)) {
          throw Error(response.error);
        }
        if (message.op === 'capture' && response.result !== message.start + message.packets.length - 1) {
          throw Error('历史回执不匹配');
        }
        this.queue.shift();
        this.bytes -= job.size;
        if (response.error) job.reject(Error(response.error));
        else job.resolve(response.result);
        this.confirmed += job.edits;
        if (message.op === 'sample') this.sampled++;
        if (message.op === 'gap') this.historicalGaps++;
        this.onAck?.(job.edits, performance.now() - job.at);
        this.report(this.status());
      }
    } catch (error) {
      this.fatal = '记录中断：' + error.message;
      for (const job of this.queue.splice(0)) job.reject(error);
      this.bytes = 0;
    } finally {
      this.working = false;
      this.report(this.status());
    }
  }

  close() {
    if (this.shutdown) return this.shutdown;
    if (this.closed) return this.writer?.done ?? Promise.resolve();
    this.closing = true;
    this.shutdown = (async () => {
      try {
        if (!this.fatal) await this.enqueue({op: 'finish'}, {internal: true});
        else if (this.working || this.scheduled) {
          while (this.working || this.scheduled) await new Promise(resolve => setTimeout(resolve, 25));
        }
      } finally {
        this.closed = true;
        await this.writer?.stop();
      }
    })();
    return this.shutdown;
  }
}

module.exports = {Recorder};
