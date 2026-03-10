from pathlib import Path

import joblib
import numpy as np

from features.indicators import FEATURE_COLS

MODEL_DIR = Path("models/saved")

_model_cache: dict = {}


def _load_model(task: str):
    """懒加载模型，首次调用后缓存在内存中。"""
    if task not in _model_cache:
        path = MODEL_DIR / f"{task}_model.pkl"
        if not path.exists():
            _model_cache[task] = None
        else:
            _model_cache[task] = joblib.load(path)
    return _model_cache[task]


def predict(df_with_indicators) -> dict:
    """对最新一行特征进行推理。

    Returns:
        dict with keys 'risk' and 'buy', values are float probabilities [0,1]
        or None if model not trained yet.
    """
    last_row = df_with_indicators[FEATURE_COLS].iloc[[-1]].fillna(0)
    result = {}
    for task in ("risk", "buy"):
        model = _load_model(task)
        if model is None:
            result[task] = None
        else:
            result[task] = float(model.predict_proba(last_row)[0, 1])
    return result


def clear_cache() -> None:
    """清除内存中的模型缓存（重新训练后调用）。"""
    _model_cache.clear()
