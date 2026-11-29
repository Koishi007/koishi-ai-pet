'use strict';

/** 事件节流：档位由事件紧迫性决定；immediate 逐条推，urgent 短窗合并，normal 长窗合并。 */

const CLASSES = {
  IMMEDIATE: 'immediate',
  URGENT: 'urgent',
  NORMAL: 'normal',
};

class Throttle {
  /** windows 是各档合并窗口毫秒数，now 可注入用于测试。 */
  constructor(windows, now) {
    this.windows = {
      [CLASSES.URGENT]: Math.max(0, windows.urgent || 0),
      [CLASSES.NORMAL]: Math.max(0, windows.normal || 0),
    };
    this.now = now || Date.now;
    this.pending = new Map();
  }

  /** 按 mergeKey 合窗：urgent 留窗口内最严重的一条，normal 只留最后一条。 */
  offer(eventClass, mergeKey, payload, severity) {
    if (eventClass === CLASSES.IMMEDIATE) {
      return { emit: true, payload };
    }
    const windowMs = this.windows[eventClass];
    if (!windowMs) {
      return { emit: true, payload };
    }
    const key = `${eventClass}:${mergeKey}`;
    const existing = this.pending.get(key);
    if (!existing) {
      const slot = { deadline: this.now() + windowMs, payload, severity: severity || 0 };
      this.pending.set(key, slot);
      return { emit: false, key };
    }
    if (eventClass === CLASSES.URGENT && (severity || 0) > existing.severity) {
      existing.payload = payload;
      existing.severity = severity || 0;
    } else if (eventClass === CLASSES.NORMAL) {
      existing.payload = payload;
    }
    return { emit: false, key };
  }

  /** 取出所有已到期的合并事件。 */
  flush() {
    const now = this.now();
    const ready = [];
    for (const [key, slot] of [...this.pending.entries()]) {
      if (slot.deadline <= now) {
        ready.push({ key, payload: slot.payload });
        this.pending.delete(key);
      }
    }
    return ready;
  }

  /** 距最近一次到期还有多少毫秒；没有待发事件返回 null。 */
  nextDelay() {
    if (this.pending.size === 0) return null;
    let earliest = Infinity;
    for (const slot of this.pending.values()) {
      earliest = Math.min(earliest, slot.deadline);
    }
    return Math.max(0, earliest - this.now());
  }

  clear() {
    this.pending.clear();
  }
}

module.exports = { CLASSES, Throttle };
