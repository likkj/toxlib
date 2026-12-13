"""core.design：对象模型、port 声明、对象完整性校验与实验类型注册表。

- ``objects``：Study / Experiment / Run / Plate / Group / Well 等 dataclass 与 ``to_dict()``
- ``ports``：ProjectStore / CheckableExperiment / EditableExperiment / BoardView
- ``validation``：对象自身完整性（不是规范校验）
- ``experiment_types``：``REGISTRY``（按实验目的注册，4 个）与目的/指标表
"""
