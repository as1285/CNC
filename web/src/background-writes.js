/**
 * 记账队列：指令发出后再慢慢写库，数据库慢或没启动都不拖住联调。
 * 按先后顺序逐条写；积压过多时丢弃新的，避免内存一直涨。
 */
export function createBackgroundWrites({ limit = 2000, onError = () => {} } = {}) {
  let chain = Promise.resolve();
  let waiting = 0;
  return {
    add(task) {
      if (waiting >= limit) {
        return false;
      }
      waiting += 1;
      chain = chain.then(task).catch(onError).finally(() => {
        waiting -= 1;
      });
      return true;
    },
    idle: () => chain,
  };
}
