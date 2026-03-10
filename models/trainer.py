from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import TimeSeriesSplit

import config
from features.indicators import FEATURE_COLS, compute_indicators
from utils.data_fetcher import get_stock_data

MODEL_DIR = Path("models/saved")


def _build_dataset(codes: list[str]) -> pd.DataFrame:
    """从多只股票历史数据构建训练集。"""
    frames = []
    for code in codes:
        try:
            df = get_stock_data(code)
            df = compute_indicators(df)

            # 计算未来 N 日收益作为标签
            df["future_ret"] = (
                df["close"].shift(-config.LABEL_HORIZON) / df["close"] - 1
            )
            df["risk_label"] = (df["future_ret"] < config.RISK_LABEL_THRESHOLD).astype(int)
            df["buy_label"]  = (df["future_ret"] > config.BUY_LABEL_THRESHOLD).astype(int)
            df["_code"] = code

            required = FEATURE_COLS + ["risk_label", "buy_label"]
            df = df.dropna(subset=required)
            if not df.empty:
                frames.append(df[required + ["_code"]])
        except Exception as e:
            print(f"    跳过 {code}: {e}")

    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def train(codes: list[str]) -> None:
    """训练风险模型和买入模型并保存到 models/saved/。

    Args:
        codes: 用于训练的股票代码列表（推荐沪深300成分股）
    """
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    print(f"构建训练数据集，共 {len(codes)} 只股票...")
    df = _build_dataset(codes)

    if df.empty:
        print("数据集为空，训练终止。")
        return

    X = df[FEATURE_COLS].values

    lgb_params = dict(
        n_estimators=300,
        learning_rate=0.05,
        num_leaves=31,
        min_child_samples=20,
        class_weight="balanced",
        random_state=42,
        verbose=-1,
    )

    for task, label_col in (("risk", "risk_label"), ("buy", "buy_label")):
        y = df[label_col].values
        pos_rate = y.mean()
        print(f"\n[{task}] 样本数: {len(y)}, 正例率: {pos_rate:.2%}")

        tscv = TimeSeriesSplit(n_splits=5)
        aucs = []
        for fold, (tr_idx, va_idx) in enumerate(tscv.split(X)):
            m = LGBMClassifier(**lgb_params)
            m.fit(X[tr_idx], y[tr_idx])
            prob = m.predict_proba(X[va_idx])[:, 1]
            if len(np.unique(y[va_idx])) > 1:
                auc = roc_auc_score(y[va_idx], prob)
            else:
                auc = 0.5
            aucs.append(auc)
            print(f"    Fold {fold + 1} AUC: {auc:.4f}")

        print(f"  平均 AUC: {np.mean(aucs):.4f}")

        # 全量数据重新训练最终模型
        final_model = LGBMClassifier(**lgb_params)
        final_model.fit(X, y)
        save_path = MODEL_DIR / f"{task}_model.pkl"
        joblib.dump(final_model, save_path)
        print(f"  模型已保存至 {save_path}")

    # 清除预测器内存缓存
    from models.predictor import clear_cache
    clear_cache()
    print("\n训练完成。")
