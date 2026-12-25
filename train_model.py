"""Train the 8-Class SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor Diagnostics RandomForest + Compiled Fast-Forest (<0.3 ms) + 9 Charts."""
import csv
import json
import os
import time
from pathlib import Path

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from sklearn.calibration import calibration_curve
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    accuracy_score, auc, brier_score_loss, classification_report,
    confusion_matrix, f1_score, log_loss, precision_score, recall_score,
    roc_auc_score, roc_curve,
)
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import label_binarize

import config as cfg

CLASSES = list(range(8))
SHORT = [
    "DHT22", "HC_SR04", "MPU6050", "MAX30102",
    "MQ135", "PIR_MOT", "SERVO", "FAULT",
]
MODEL_FEATS = [
    "voltage_v", "current_ma", "signal_freq_hz", "noise_rms_mv",
    "duty_cycle_pct", "i2c_pullup_ok", "response_time_ms", "temp_drift_c", "snr_db",
]
COLORS = ["#10b981", "#38bdf8", "#a78bfa", "#fb7185", "#f59e0b", "#2dd4bf", "#60a5fa", "#ef4444"]

plt.rcParams.update({
    "figure.facecolor": "white", "axes.facecolor": "#fafafa",
    "axes.grid": True, "grid.alpha": 0.25, "font.size": 9,
})


def export_fast_forest(clf: RandomForestClassifier):
    trees = []
    for est in clf.estimators_:
        t = est.tree_
        left, right, feat, thr = t.children_left, t.children_right, t.feature, t.threshold
        raw_v = t.value[:, 0, :]

        def _pack(node_idx: int):
            l_id = int(left[node_idx])
            if l_id == -1:
                row = raw_v[node_idx]
                s = float(np.sum(row))
                if s <= 0.0:
                    return ()
                return tuple((int(ci), float(v / s)) for ci, v in enumerate(row) if v > 0.0)
            return (int(feat[node_idx]), float(thr[node_idx]), _pack(l_id), _pack(int(right[node_idx])))

        trees.append(_pack(0))
    return tuple(trees)


def compile_fast_forest_source(clf: RandomForestClassifier, n_classes: int = 8) -> str:
    inv = 1.0 / len(clf.estimators_)
    acc_vars = ",".join(f"t{i}" for i in range(n_classes))
    lines = ["def fast_predict_proba(x):", f"    {acc_vars}=" + "0.0," * (n_classes - 1) + "0.0"]
    for est in clf.estimators_:
        tr = est.tree_
        left, right, feat, thr = tr.children_left, tr.children_right, tr.feature, tr.threshold
        raw_v = tr.value[:, 0, :]

        def emit(node, indent):
            sp = "    " * indent
            l_id = int(left[node])
            if l_id == -1:
                row = raw_v[node]
                s = float(np.sum(row))
                if s <= 0.0:
                    lines.append(f"{sp}pass")
                    return
                assigns = [f"t{ci}+={float(v / s):.6f}" for ci, v in enumerate(row) if v > 0.0]
                lines.append(f"{sp}" + "; ".join(assigns))
                return
            lines.append(f"{sp}if x[{int(feat[node])}] <= {float(thr[node]):.7g}:")
            emit(l_id, indent + 1)
            lines.append(f"{sp}else:")
            emit(int(right[node]), indent + 1)

        emit(0, 1)
    ret_expr = ", ".join(f"t{i}*{inv:.8f}" for i in range(n_classes))
    lines.append(f"    return ({ret_expr})")
    return "\n".join(lines) + "\n"


def load_data():
    xs, ys = [], []
    with cfg.DATASET_CSV_PATH.open("r", encoding="utf-8-sig", newline="") as f:
        rd = csv.reader(f)
        hdr = next(rd)
        c = {k: i for i, k in enumerate(hdr)}
        i_sid = c["state_id"]
        i_mod = [c[k] for k in MODEL_FEATS]
        for r in rd:
            try:
                xs.append([float(r[i]) for i in i_mod])
                ys.append(int(r[i_sid]))
            except (ValueError, IndexError):
                continue
    return np.asarray(xs, dtype=np.float32), np.asarray(ys, dtype=np.int8)


def plot_cm_pair(cm, labels, title, out_path):
    cm_norm = cm.astype(float) / np.maximum(cm.sum(axis=1, keepdims=True), 1)
    fig, axes = plt.subplots(1, 2, figsize=(13, 5.4), dpi=180)
    for ax, mat, fmt, sub, vmax in [
        (axes[0], cm, "{:,.0f}", "Counts", max(1, cm.max())),
        (axes[1], cm_norm * 100.0, "{:.1f}%", "Normalized Recall (%)", 100.0),
    ]:
        im = ax.imshow(mat, cmap="Blues", vmin=0, vmax=vmax)
        ax.set_xticks(range(len(labels))); ax.set_xticklabels(labels, rotation=32, ha="right")
        ax.set_yticks(range(len(labels))); ax.set_yticklabels(labels)
        ax.set_xlabel("Predicted Class"); ax.set_ylabel("Actual Class"); ax.set_title(sub, fontweight="bold")
        ax.grid(False)
        thresh = vmax * 0.55
        for i in range(mat.shape[0]):
            for j in range(mat.shape[1]):
                val = mat[i, j]
                ax.text(j, i, fmt.format(val), ha="center", va="center",
                        color="white" if val > thresh else "#111111", fontsize=8 if len(labels) > 2 else 11)
        fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    fig.suptitle(title, fontsize=12, fontweight="bold")
    fig.tight_layout(rect=[0, 0, 1, 0.94])
    fig.savefig(out_path); plt.close(fig)


def plot_feature_profiles(X, y):
    rng = np.random.default_rng(42)
    idx = {k: i for i, k in enumerate(MODEL_FEATS)}
    fig, axes = plt.subplots(2, 2, figsize=(12, 8), dpi=180)
    pairs = [
        (axes[0, 0], "voltage_v", "Supply Voltage (V) Distribution: Healthy vs Fault"),
        (axes[0, 1], "current_ma", "Operating Current Draw (mA) Across Sensors"),
        (axes[1, 0], "noise_rms_mv", "Signal Noise RMS (mV): Healthy vs Fault"),
        (axes[1, 1], "snr_db", "Signal-to-Noise Ratio (dB) Separation"),
    ]
    m_ok = y < 7
    m_fl = y == 7
    for ax, col, ttl in pairs:
        ci = idx[col]
        ok_s = X[m_ok, ci]
        fl_s = X[m_fl, ci]
        if len(ok_s) > 15000:
            ok_s = ok_s[rng.choice(len(ok_s), 15000, replace=False)]
        if len(fl_s) > 8000:
            fl_s = fl_s[rng.choice(len(fl_s), 8000, replace=False)]
        ax.hist(ok_s, bins=30, color="#10b981", alpha=0.72, label="Healthy Sensors (0..6)")
        ax.hist(fl_s, bins=25, color="#ef4444", alpha=0.72, label="Wiring Fault / Noise (7)")
        ax.set_title(ttl, fontweight="bold")
        ax.set_xlabel(col); ax.set_ylabel("Samples"); ax.legend()
    fig.suptitle(f"{cfg.BRAND_NAME} Sensor Electrical Feature Profiles (Healthy vs Fault)", fontsize=13, fontweight="bold")
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    fig.savefig(cfg.REPORTS_DIR / "01_sensor_feature_profiles.png"); plt.close(fig)


def plot_operating_ranges(X, y):
    rng = np.random.default_rng(42)
    idx = {k: i for i, k in enumerate(MODEL_FEATS)}
    sampled = {}
    for s in CLASSES:
        inds = np.where(y == s)[0]
        sampled[s] = X[rng.choice(inds, size=min(1200, len(inds)), replace=False)]
    fig, axes = plt.subplots(2, 2, figsize=(13, 8.2), dpi=180)
    panels = [
        (axes[0, 0], "voltage_v", "Operating Voltage (V) by Sensor Class"),
        (axes[0, 1], "current_ma", "Current Consumption (mA) by Sensor Class"),
        (axes[1, 0], "signal_freq_hz", "Signal Frequency (Hz) by Sensor Class"),
        (axes[1, 1], "snr_db", "Signal-to-Noise Ratio (dB) by Sensor Class"),
    ]
    for ax, col, ttl in panels:
        data = [sampled[s][:, idx[col]] for s in CLASSES]
        bp = ax.boxplot(data, patch_artist=True, showfliers=False)
        for patch, colr in zip(bp["boxes"], COLORS):
            patch.set_facecolor(colr); patch.set_alpha(0.68)
        ax.set_xticks(range(1, 9)); ax.set_xticklabels(SHORT, rotation=28, ha="right")
        ax.set_title(ttl, fontweight="bold")
    fig.suptitle("8-Class Sensor Electrical Operating Regimes", fontsize=13, fontweight="bold")
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    fig.savefig(cfg.REPORTS_DIR / "02_sensor_operating_ranges.png"); plt.close(fig)


def main():
    t0 = time.time()
    cfg.MODELS_DIR.mkdir(parents=True, exist_ok=True)
    cfg.REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    meta = json.loads(cfg.META_PATH.read_text(encoding="utf-8")) if cfg.META_PATH.exists() else {}
    class_names = [meta[str(i)]["state_name"] for i in CLASSES] if meta else SHORT

    print("[1/4] Loading sensor diagnostic dataset...")
    X, y = load_data()
    print(f"      Total rows: {len(y):,} | Features: {len(MODEL_FEATS)} | Classes: {len(CLASSES)}")

    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.20, stratify=y, random_state=42)
    if len(y_train) > 24000:
        sub_idx, _ = train_test_split(np.arange(len(y_train)), train_size=24000, stratify=y_train, random_state=42)
    else:
        sub_idx = np.arange(len(y_train))
    X_tr_sub, y_tr_sub = X_train[sub_idx], y_train[sub_idx]

    print("[2/4] Training Lightweight RandomForestClassifier (Pi Zero 2 W optimized: 16->64 trees)...")
    tree_steps = [16, 32, 48, 64]
    clf = RandomForestClassifier(
        n_estimators=tree_steps[0], max_depth=10, min_samples_leaf=12,
        max_samples=0.6, max_features="sqrt", n_jobs=min(2, os.cpu_count() or 1),
        warm_start=True, random_state=42,
    )
    tr_f1s, va_f1s, tr_losses, va_losses = [], [], [], []
    proba_test = None
    for n_t in tree_steps:
        clf.n_estimators = n_t
        clf.fit(X_train, y_train)
        p_tr = clf.predict_proba(X_tr_sub)
        p_te = clf.predict_proba(X_test)
        tr_f1s.append(float(f1_score(y_tr_sub, np.argmax(p_tr, axis=1), average="macro")))
        va_f1s.append(float(f1_score(y_test, np.argmax(p_te, axis=1), average="macro")))
        tr_losses.append(float(log_loss(y_tr_sub, p_tr, labels=CLASSES)))
        va_losses.append(float(log_loss(y_test, p_te, labels=CLASSES)))
        proba_test = p_te
        print(f"      Trees={n_t:>2} | Train Macro-F1={tr_f1s[-1]:.4f} | Val Macro-F1={va_f1s[-1]:.4f} | Val LogLoss={va_losses[-1]:.4f}")

    # Compile to exact native Python bytecode (Fast-Forest < 0.3 ms/sample!)
    ff_src = compile_fast_forest_source(clf, len(CLASSES))
    cfg.FAST_FOREST_PATH.write_text(ff_src, encoding="utf-8")
    ff_ns = {}
    exec(compile(ff_src, str(cfg.FAST_FOREST_PATH), "exec"), ff_ns)
    ff_fn = ff_ns["fast_predict_proba"]
    fast_forest = export_fast_forest(clf)

    sample_tup = tuple(float(v) for v in X_test[0])
    sk_p0 = clf.predict_proba(X_test[:1])[0]
    ff_p0 = ff_fn(sample_tup)
    max_diff = float(np.max(np.abs(sk_p0 - np.array(ff_p0))))
    assert max_diff < 1e-4, f"Fast forest mismatch: {max_diff}"

    # Benchmark per-sample latency
    for _ in range(500):
        ff_fn(sample_tup)
    ff_times = []
    for _ in range(2000):
        ts = time.perf_counter()
        ff_fn(sample_tup)
        ff_times.append((time.perf_counter() - ts) * 1000.0)
    fast_latency_ms = round(float(np.mean(ff_times)), 4)
    fast_p95_ms = round(float(np.percentile(ff_times, 95)), 4)

    t_sk = time.perf_counter()
    for _ in range(150):
        clf.predict_proba(X_test[:1])
    sk_latency_ms = round(((time.perf_counter() - t_sk) / 150.0) * 1000.0, 3)

    print(f"      [LATENCY] Fast-Forest={fast_latency_ms:.4f} ms (p95={fast_p95_ms:.4f} ms) vs sklearn={sk_latency_ms:.3f} ms | max_diff={max_diff:.2e}")

    print("[3/4] Computing 8-Class & Binary metrics + Calibration...")
    y_pred = np.argmax(proba_test, axis=1)
    acc = float(accuracy_score(y_test, y_pred))
    macro_f1 = float(f1_score(y_test, y_pred, average="macro"))
    weighted_f1 = float(f1_score(y_test, y_pred, average="weighted"))
    macro_prec = float(precision_score(y_test, y_pred, average="macro", zero_division=0))
    macro_rec = float(recall_score(y_test, y_pred, average="macro", zero_division=0))
    macro_auc = float(roc_auc_score(y_test, proba_test, multi_class="ovr", average="macro"))
    val_ll = float(va_losses[-1])

    cm8 = confusion_matrix(y_test, y_pred, labels=CLASSES)
    rep_txt = classification_report(y_test, y_pred, labels=CLASSES, target_names=class_names, digits=4, zero_division=0)
    rep_dict = classification_report(y_test, y_pred, labels=CLASSES, target_names=class_names, output_dict=True, zero_division=0)

    # Binary: 0 = HEALTHY_SENSOR (0..6), 1 = WIRING_FAULT (7)
    bin_test = (y_test == 7).astype(int)
    bin_pred = (y_pred == 7).astype(int)
    p_fault = np.clip(proba_test[:, 7], 0.0, 1.0)
    cm2 = confusion_matrix(bin_test, bin_pred, labels=[0, 1])
    b_acc = float(accuracy_score(bin_test, bin_pred))
    b_prec = float(precision_score(bin_test, bin_pred, zero_division=0))
    b_rec = float(recall_score(bin_test, bin_pred, zero_division=0))
    b_f1 = float(f1_score(bin_test, bin_pred, zero_division=0))
    b_macro_f1 = float(f1_score(bin_test, bin_pred, average="macro"))
    brier = float(brier_score_loss(bin_test, p_fault))
    prob_true, prob_pred = calibration_curve(bin_test, p_fault, n_bins=10, strategy="uniform")
    bin_rep_txt = classification_report(bin_test, bin_pred, target_names=["HEALTHY", "FAULT"], digits=4, zero_division=0)

    print("[4/4] Exporting 9 high-DPI publication charts, CSV matrices & model...")
    plot_feature_profiles(X, y)
    plot_operating_ranges(X, y)
    plot_cm_pair(
        cm8, SHORT,
        f"8-Class Sensor Classifier Confusion Matrix (Test n={len(y_test):,} | Acc={acc*100:.2f}% | Macro F1={macro_f1:.4f})",
        cfg.REPORTS_DIR / "03_confusion_matrix_multiclass.png",
    )
    plot_cm_pair(
        cm2, ["HEALTHY", "FAULT"],
        f"Binary Fault Detection Confusion Matrix (Acc={b_acc*100:.2f}% | F1={b_f1:.4f})",
        cfg.REPORTS_DIR / "04_confusion_matrix_binary.png",
    )

    x_pos = np.arange(len(CLASSES)); bw = 0.26
    precs = [rep_dict[n]["precision"] for n in class_names]
    recs = [rep_dict[n]["recall"] for n in class_names]
    f1s = [rep_dict[n]["f1-score"] for n in class_names]
    fig, ax = plt.subplots(figsize=(12, 5.2), dpi=180)
    ax.bar(x_pos - bw, precs, bw, label="Precision", color="#1f77b4")
    ax.bar(x_pos, recs, bw, label="Recall", color="#10b981")
    ax.bar(x_pos + bw, f1s, bw, label="F1-Score", color="#f59e0b")
    ax.axhline(macro_f1, color="#ef4444", linestyle="--", lw=1.6, label=f"Macro F1 = {macro_f1:.4f}")
    ax.set_xticks(x_pos); ax.set_xticklabels(SHORT, rotation=25, ha="right")
    ax.set_ylim(0, 1.08); ax.set_ylabel("Score")
    ax.set_title("Per-Class Precision, Recall & F1-Score (Held-Out Sensor Test Set)", fontweight="bold")
    ax.legend(loc="lower right")
    fig.tight_layout(); fig.savefig(cfg.REPORTS_DIR / "05_per_class_precision_recall_f1.png"); plt.close(fig)

    fig, axes = plt.subplots(1, 2, figsize=(12, 4.8), dpi=180)
    axes[0].plot(tree_steps, tr_f1s, marker="o", lw=2, label="Train Macro F1")
    axes[0].plot(tree_steps, va_f1s, marker="s", lw=2, label="Validation Macro F1")
    axes[0].set_title("Macro F1 Convergence", fontweight="bold")
    axes[0].set_xlabel("Trees (Warm-Start)"); axes[0].set_ylabel("Macro F1"); axes[0].legend()
    axes[1].plot(tree_steps, tr_losses, marker="o", lw=2, label="Train Log-Loss")
    axes[1].plot(tree_steps, va_losses, marker="s", lw=2, label="Validation Log-Loss")
    axes[1].set_title("Multi-Class Log-Loss Convergence", fontweight="bold")
    axes[1].set_xlabel("Trees (Warm-Start)"); axes[1].set_ylabel("Log-Loss"); axes[1].legend()
    fig.suptitle("Random Forest Training Curves (Raspberry Pi Zero 2 W Optimized)", fontsize=13, fontweight="bold")
    fig.tight_layout(rect=[0, 0, 1, 0.94])
    fig.savefig(cfg.REPORTS_DIR / "06_training_curves_f1_loss.png"); plt.close(fig)

    y_bin = label_binarize(y_test, classes=CLASSES)
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 5.2), dpi=180)
    grid = np.linspace(0, 1, 200)
    tprs = []
    for i in CLASSES:
        fpr, tpr, _ = roc_curve(y_bin[:, i], proba_test[:, i])
        tprs.append(np.interp(grid, fpr, tpr)); tprs[-1][0] = 0.0
        axes[0].plot(fpr, tpr, lw=1.4, color=COLORS[i], label=f"{SHORT[i]} (AUC={auc(fpr, tpr):.4f})")
    mean_tpr = np.mean(tprs, axis=0); mean_tpr[-1] = 1.0
    axes[0].plot(grid, mean_tpr, "k--", lw=2.0, label=f"Macro Avg (AUC={macro_auc:.4f})")
    axes[0].plot([0, 1], [0, 1], color="#999999", linestyle=":", lw=1)
    axes[0].set_title("Multi-Class ROC Curves (One-vs-Rest)", fontweight="bold")
    axes[0].set_xlabel("False Positive Rate"); axes[0].set_ylabel("True Positive Rate")
    axes[0].legend(fontsize=7.5, loc="lower right")

    axes[1].plot([0, 1], [0, 1], "k--", lw=1.3, label="Perfect Calibration")
    axes[1].plot(prob_pred, prob_true, marker="o", lw=2, color="#ef4444", label=f"Fault Detector (Brier={brier:.5f})")
    axes[1].set_title("Probability Calibration (Healthy vs Wiring Fault)", fontweight="bold")
    axes[1].set_xlabel("Mean Predicted Probability (Fault)"); axes[1].set_ylabel("Fraction of Actual Faults")
    axes[1].legend(loc="upper left")
    fig.suptitle("Discrimination (ROC-AUC) & Fault Calibration", fontsize=13, fontweight="bold")
    fig.tight_layout(rect=[0, 0, 1, 0.94])
    fig.savefig(cfg.REPORTS_DIR / "07_roc_and_probability_calibration.png"); plt.close(fig)

    rng = np.random.default_rng(42)
    c_idx = rng.choice(len(X), size=min(30000, len(X)), replace=False)
    corr = np.corrcoef(X[c_idx], rowvar=False)
    fig, axes = plt.subplots(1, 2, figsize=(13.5, 5.4), dpi=180)
    imps = clf.feature_importances_
    order = np.argsort(imps)
    axes[0].barh([MODEL_FEATS[i] for i in order], imps[order], color="#0284c7")
    for k, i in enumerate(order):
        axes[0].text(imps[i] + 0.004, k, f"{imps[i]:.3f}", va="center", fontsize=8.5)
    axes[0].set_xlim(0, max(imps) * 1.18)
    axes[0].set_title("Feature Importance (Sensor Classifier)", fontweight="bold")
    axes[0].set_xlabel("Importance")

    im = axes[1].imshow(corr, cmap="coolwarm", vmin=-1, vmax=1)
    axes[1].set_xticks(range(len(MODEL_FEATS))); axes[1].set_xticklabels(MODEL_FEATS, rotation=38, ha="right", fontsize=8)
    axes[1].set_yticks(range(len(MODEL_FEATS))); axes[1].set_yticklabels(MODEL_FEATS, fontsize=8)
    axes[1].set_title("Sensor Feature Correlation Matrix", fontweight="bold")
    axes[1].grid(False)
    for i in range(corr.shape[0]):
        for j in range(corr.shape[1]):
            axes[1].text(j, i, f"{corr[i, j]:.1f}", ha="center", va="center",
                         color="white" if abs(corr[i, j]) > 0.6 else "#111111", fontsize=7.2)
    fig.colorbar(im, ax=axes[1], fraction=0.046, pad=0.04)
    fig.tight_layout(); fig.savefig(cfg.REPORTS_DIR / "08_feature_importance_and_correlation.png"); plt.close(fig)

    # Chart 9: Edge Inference Response Time Benchmark (Compiled Fast-Forest vs sklearn)
    fig, axes = plt.subplots(1, 2, figsize=(12.2, 4.7), dpi=180)
    axes[0].bar(["Compiled Fast-Forest\n(Edge Bytecode)", "Standard scikit-learn\n(predict_proba)"],
                [fast_latency_ms, sk_latency_ms], color=["#10b981", "#64748b"], width=0.5)
    axes[0].axhline(0.3, color="#ef4444", linestyle="--", lw=1.5, label="Target Edge Budget (0.3 ms)")
    axes[0].text(0, fast_latency_ms, f"{fast_latency_ms:.4f} ms", ha="center", va="bottom", fontweight="bold")
    axes[0].text(1, sk_latency_ms, f"{sk_latency_ms:.3f} ms", ha="center", va="bottom", fontweight="bold")
    axes[0].set_ylabel("Latency (ms / sample)")
    axes[0].set_title("Edge Inference Response Time Comparison", fontweight="bold")
    axes[0].legend()

    clipped = np.clip(ff_times, 0, np.percentile(ff_times, 99))
    axes[1].hist(clipped, bins=30, color="#38bdf8", alpha=0.85)
    axes[1].axvline(fast_latency_ms, color="#10b981", lw=2, label=f"Mean = {fast_latency_ms:.4f} ms")
    axes[1].axvline(fast_p95_ms, color="#f59e0b", lw=2, linestyle="--", label=f"P95 = {fast_p95_ms:.4f} ms")
    axes[1].set_title("Fast-Forest Per-Sample Latency Distribution (n=2,000)", fontweight="bold")
    axes[1].set_xlabel("Response Time (ms)"); axes[1].set_ylabel("Calls"); axes[1].legend()
    fig.suptitle(f"{cfg.BRAND_NAME} Edge AI Speed Verification (Sub-0.3ms Target)", fontsize=13, fontweight="bold")
    fig.tight_layout(rect=[0, 0, 1, 0.94])
    fig.savefig(cfg.REPORTS_DIR / "09_edge_latency_benchmark.png"); plt.close(fig)

    # Export CSVs & TXT
    with (cfg.REPORTS_DIR / "confusion_matrix_8class.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["actual\\pred"] + class_names)
        for i, name in enumerate(class_names):
            w.writerow([name] + [int(v) for v in cm8[i]])

    with (cfg.REPORTS_DIR / "confusion_matrix_binary.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["actual\\pred", "HEALTHY", "FAULT"])
        w.writerow(["HEALTHY", int(cm2[0, 0]), int(cm2[0, 1])])
        w.writerow(["FAULT", int(cm2[1, 0]), int(cm2[1, 1])])

    with (cfg.REPORTS_DIR / "classification_report.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["class", "precision", "recall", "f1_score", "support"])
        for k, v in rep_dict.items():
            if isinstance(v, dict):
                w.writerow([k, round(v["precision"], 5), round(v["recall"], 5), round(v["f1-score"], 5), v["support"]])

    full_txt = (
        f"=== {cfg.APP_TITLE.upper()} — 8-CLASS SENSOR DIAGNOSTICS REPORT ===\n"
        f"Train Rows           : {len(y_train):,}\n"
        f"Held-Out Test Rows   : {len(y_test):,}\n"
        f"8-Class Accuracy     : {acc:.4f} ({acc*100:.2f}%)\n"
        f"Macro F1             : {macro_f1:.4f}\n"
        f"Weighted F1          : {weighted_f1:.4f}\n"
        f"Macro ROC-AUC        : {macro_auc:.4f}\n"
        f"Test Log-Loss        : {val_ll:.5f}\n"
        f"Binary Fault Acc     : {b_acc:.4f} ({b_acc*100:.2f}%) | Brier: {brier:.5f}\n"
        f"Fast-Forest Latency  : {fast_latency_ms:.4f} ms/sample (p95={fast_p95_ms:.4f} ms vs sklearn {sk_latency_ms:.3f} ms)\n\n"
        "--- 8-Class Classification Report ---\n" + rep_txt +
        "\n--- Binary Fault Detection Report ---\n" + bin_rep_txt
    )
    (cfg.REPORTS_DIR / "classification_report.txt").write_text(full_txt, encoding="utf-8")

    summary = {
        "model_type": "RandomForestClassifier (64 trees, max_depth=10) + Compiled Fast-Forest Bytecode",
        "features": MODEL_FEATS,
        "train_rows": int(len(y_train)),
        "test_rows": int(len(y_test)),
        "fast_inference_ms": fast_latency_ms,
        "fast_p95_ms": fast_p95_ms,
        "sklearn_inference_ms": sk_latency_ms,
        "metrics_8class": {
            "accuracy": round(acc, 5), "macro_f1": round(macro_f1, 5), "weighted_f1": round(weighted_f1, 5),
            "macro_precision": round(macro_prec, 5), "macro_recall": round(macro_rec, 5),
            "macro_roc_auc": round(macro_auc, 5), "log_loss": round(val_ll, 5),
        },
        "metrics_binary": {
            "accuracy": round(b_acc, 5), "precision": round(b_prec, 5), "recall": round(b_rec, 5),
            "f1": round(b_f1, 5), "macro_f1": round(b_macro_f1, 5), "brier_score": round(brier, 5),
        },
        "feature_importances": {f: round(float(v), 5) for f, v in zip(MODEL_FEATS, clf.feature_importances_)},
        "runtime_seconds": round(time.time() - t0, 1),
    }
    (cfg.REPORTS_DIR / "metrics_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    joblib.dump({
        "model": clf,
        "fast_forest": fast_forest,
        "fast_forest_py": str(cfg.FAST_FOREST_PATH),
        "features": MODEL_FEATS,
        "classes": CLASSES,
        "class_names": class_names,
        "short_names": SHORT,
        "metadata": meta,
        "summary": summary,
    }, cfg.MODEL_PATH, compress=3)

    saved = sorted(p.name for p in cfg.REPORTS_DIR.iterdir() if p.is_file() and p.suffix != ".zip")
    print("\n================ SENSOR COACH AI TRAINING COMPLETE ================")
    print(f"8-Class Acc         : {acc*100:.2f}% | Macro F1: {macro_f1:.4f} | ROC-AUC: {macro_auc:.4f}")
    print(f"Binary Fault Acc    : {b_acc*100:.2f}% | Brier: {brier:.5f}")
    print(f"Fast-Forest Latency : {fast_latency_ms:.4f} ms/sample (sklearn: {sk_latency_ms:.3f} ms)")
    print(f"Saved Reports       : {len(saved)} artifacts in {cfg.REPORTS_DIR}")
    print("===================================================================\n")


if __name__ == "__main__":
    main()
