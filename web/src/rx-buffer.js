/**
 * 最近回包缓存。位置用累计序号表示，旧回包被挤掉后，之前取的位置仍然有效。
 * 不能用数组长度当位置：存满后长度不再增长，等新回包的测试会一直等到超时。
 */
export class RxBuffer {
  constructor(limit = 2000) {
    this.limit = limit;
    this.items = [];
    this.dropped = 0;
  }

  push(text) {
    this.items.push(text);
    // 攒够一批再裁，避免每条回包都搬动整个数组
    if (this.items.length > this.limit * 1.25) {
      const extra = this.items.length - this.limit;
      this.items.splice(0, extra);
      this.dropped += extra;
    }
  }

  /** 当前位置；之后收到的回包都算“新的”。 */
  mark() {
    return this.dropped + this.items.length;
  }

  listSince(mark) {
    return this.items.slice(Math.max(0, mark - this.dropped));
  }

  since(mark) {
    return this.listSince(mark).join("\n");
  }

  last(count) {
    return this.items.slice(-count).join("\n");
  }

  /** 从新到旧找第一条符合的回包，找不到返回空串。 */
  findLast(test, mark = 0) {
    const from = Math.max(0, mark - this.dropped);
    for (let index = this.items.length - 1; index >= from; index -= 1) {
      if (test(this.items[index])) {
        return this.items[index];
      }
    }
    return "";
  }
}
