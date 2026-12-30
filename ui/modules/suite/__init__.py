"""自动化套件（点检测试 / 专项测试 → 回归）的各层实现。

- ``model``      测试项的运行时状态：勾选、参数、结果
- ``results``    结果串分类与计数
- ``scheduler``  队列调度：串行执行、超时、跳过、失败即停、停止（不碰界面）
- ``wiring``     测试项名 → 控制器 / Runner
- ``settings``   勾选、参数的保存与旧版迁移
- ``suite_log``  实时日志：文件 + 界面
- ``report``     汇总文本、TXT / CSV / Word
- ``item_tree``  测试项列表
- ``item_panel`` 选中项的参数区

页面本身在 ``ui/modules/auto_test_runner.py``，只负责把这些拼起来。
"""
