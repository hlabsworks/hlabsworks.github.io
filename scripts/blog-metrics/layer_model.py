#!/usr/bin/env python3
"""layer_model.py — 5分プロファイル（SolarChargeController の energy_profile_5min 相当）から
系統連系点のエネルギー収支で真の家庭負荷 load_true を復元し、太陽光・蓄電池の有無で
4層（L0/L1/L2/L3）の請求期間ベース比較を行う。

設計根拠: 設計書（非公開）。
本ファイルのコメントで参照する「§」はこの DDR の節番号。

前提の訂正（DDR §0、必読）: パワコンの consumption_w は独立計測ではなく
max(0, solar_w + buy_w − sell_w) の導出値であり、逆潮流時に0へ張り付くため
真の家庭負荷を表さない（実測7日平均で67%しか説明しない）。本モデルは consumption_w /
consumption_kwh を一切使わず、下記の恒等式（DDR §1）で真の負荷を復元する:

  load_true(t) = solar_w(t) + nichicon_pv_w(t) − nichicon_battery_w(t)
               + buy_w(t) − sell_w(t) + eco_ac_out_w(t) − eco_ac_in_w(t)

日次ゲート（DDR §3・§0既知のノイズ、オーナー承認機能・2026-09-06、閾値緩和2026-09-20）:
nichicon_realtime_historyは300秒瞬時値のためジッタで5分バケットを1個落とすのは常態。
resolve_day_buckets()が、1日あたりチャネル（nichicon_socを含む）ごとの欠落スロット数が
INTERPOLATION_MAX_GAP(6)個以下なら前後の実測値で線形補間して埋める（先頭/末尾の欠落は
最近傍値）。いずれかのチャネルで7個以上の欠落・バケット行数超過・想定外時刻のバケット混入・
bucket_at重複・プロファイル自体が無い場合は当該日を不採用のまま（period_incomplete/
profile_missing）にし、捏造しない。
補間結果は各レコードの interpolated_buckets（補間したチャネル値の合計数）と
interpolated_slots（補間が発生した時刻スロットの実数、QA再レビュー2026-09-06 #6で追加）に
記録する。

請求期間の使用可能日が90%未満の月はL0〜L2をunavailableにする（オーナー決定2026-09-20）。
90%以上100%未満（usableな日が連続でなくてよい）の月は、usableな日のみで求めたbuy_kwh/
sell_kwhを「期間日数／usable日数」で月額換算(scale_factor)してからcompute_billに渡し、
各層(L0〜L2)に estimation:"scaled" / days_usable / days_total / scale_factor /
excluded_dates（除外日と理由コード）を付与する。100%usableな月は estimation:"full"
（従来どおりスケールなし）。L3（実測）はこのスケーリングと無関係（請求実績・センサー日次を
そのまま使う）ため、scaledの月ではL0〜L2が日数比換算の推定値、L3が実請求という非対称が
生じる（_note・開示表で開示）。暫定単価（未確定請求月への直近確定月フォールバック）は
確定月表示には使わない（build_in_progressのみで許容）。

層の定義（オーナー決定 2026-09-05）:
  L0 = 太陽光・蓄電池・本システムなし（推定、buy_L0 = load_true 全量買電）
  L1 = 太陽光のみ 9.4kW 全量（推定、DDR §2.3）
  L2 = 太陽光＋ニチコン ESS-H2L1（推定、DDR §2.4。蓄電池の充電は実測 nichicon_battery_w を
       参照せず、西屋根 PV の配分規則と SOC の空き容量で決める。L2_NICHICON_CHARGE_MODEL 参照）
  L3 = 全部導入（実測。bill_model.build_month_record の bill_actual と同一。2026-11-28 以降は
       SolarChargeController がニチコンへの AC 充電も制御しているため、L3−L2 の「SCC の効果」は
       DELTA への振り分けとニチコンへの余剰取り込みの両方を含む）

入力:
  - 5分プロファイル CSV（stdin または --profile）。列名は energy_profile_5min のカラム名
    (bucket_at, solar_w, buy_w, sell_w, nichicon_pv_w, nichicon_battery_w, nichicon_soc,
    eco_ac_in_w, eco_ac_out_w, power_n, nichicon_n, ecoflow_n) を正とし、退避済み
    energy-archive/solarchgctl/profile_5min/*.csv の列名（bucket, n_p, n_n, n_e 等）も
    別名として受け付ける（COLUMN_ALIASES 参照）。eco_usb_out_w は負荷復元に使わない
    （オーナー決定）ため読み捨てる。
  - scripts/blog-metrics/tariff.json、data/metrics/daily.json、
    data/metrics/official_sell.json、data/metrics/official_buy.json
    （すべて bill_model.py と共用。料金計算ロジックは import して二重実装しない）
出力:
  - data/metrics/layers.json（公開・時間帯粒度やS/N等の在宅推定可能情報は含めない）
  - scripts/blog-metrics/.cache/daily_load.json（暦日ごとの復元負荷 kWh。bill_model.py が
    bill_l0_no_solar の算出に使う中間ファイル。Hugo は読まないため data/metrics/ には置かず
    .gitignore 済みの .cache/ に置く。時間帯粒度は含まない。QA #3/#12 対応: L0 の算出元は
    本ファイルの day_is_usable()/build_daily_load() 一箇所のみとし、bill_model.py 側では
    再計算しない）

5分プロファイルは SSH → stdin のメモリ経由のみで扱い、ファイルには書かない
（DDR §4。--profile はローカル開発・テスト用のみ）。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from dataclasses import dataclass, replace as dataclass_replace
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bill_model  # noqa: E402
import delta_model  # noqa: E402

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent

DEFAULT_TARIFF_PATH = SCRIPT_DIR / "tariff.json"
DEFAULT_DAILY_PATH = REPO_ROOT / "data" / "metrics" / "daily.json"
DEFAULT_OFFICIAL_SELL_PATH = REPO_ROOT / "data" / "metrics" / "official_sell.json"
DEFAULT_OFFICIAL_BUY_PATH = REPO_ROOT / "data" / "metrics" / "official_buy.json"
DEFAULT_OUT_PATH = REPO_ROOT / "data" / "metrics" / "layers.json"
DEFAULT_DAILY_LOAD_OUT_PATH = SCRIPT_DIR / ".cache" / "daily_load.json"

BUCKET_MINUTES = 5
DAY_BUCKETS = 24 * 60 // BUCKET_MINUTES  # 288
# オーナー決定2026-09-20: usable日が請求期間の90%未満ならL0〜L2はunavailable（按分・満月
# 換算しない。部分月をあたかも満月であるかのように compute_bill すると L0 が系統的に過小
# 評価される。実例: 1日欠測で3.2%過小 = ¥33,173 vs ¥34,258）。90%以上100%未満は
# usableな日（連続でなくてよい）のみで求めたbuy_kwh/sell_kwhを「期間日数／usable日数」で
# 換算(scale_factor)してから compute_bill に渡す（build_month_layers参照）。
MONTH_USABLE_FRACTION_THRESHOLD = 0.90
MAX_EXPORT_WARN_W = 9400  # DDR §2.6: PCS合計9.9kW、9400W超で無音丸めせずstderr警告

# 設計判断(2026-09-23/26「速報＋改訂」方式、QA指摘2026-09-26で正本を1箇所に統一):
# 請求期間の終了からこの日数以上経てば、preliminary_months[]の候補にする
# （monthly_report.pyの速報公開判定もこの値を使う。layer_model.pyがpreliminary_months
# を計算する唯一の場所であり、monthly_report.pyはlayer_modelをimportしてこの値を使う）。
PRELIMINARY_DELAY_DAYS = 2

# 蓄電池パラメータ（出典 https://www.nichicon.co.jp/products/ess/essh2l1.html 取得 2026-09-05、
# 実測較正2026-09-01で上書き。DDR §2.4）。
BATTERY_CHARGE_KWH_PER_100SOC = 10.4  # 実測: SOC 23→100%充電積分 7.99kWh
BATTERY_DISCHARGE_KWH_PER_100SOC = 8.92  # 実測: 放電9.01kWhでSOC降下101%
BATTERY_MAX_DISCHARGE_KW = 5.9  # 定格出力

PV_CAPACITY_KW = 9.4  # L1 全量（FIT設備認定が9.4kW一体、オーナー決定）

# L2 の蓄電池充電モデル（2026-12-02 変更）。2026-11-28 から SolarChargeController がニチコンを
# ECHONET Lite で制御し、主屋根の売電余剰を AC 充電で取り込むようになった（SCC 側
# docs/design/20261123_nichicon-surplus-charge-ddr.md）。それ以降の実測 nichicon_battery_w は
# 介入の結果（AC 充電分と、AC 充電で早く満充電になって西屋根 PV の充電が止まる分）を含むため、
# 「太陽光＋蓄電池、SCC なし」の反実仮想の充電量には使えない（旧 min(nb, npv) は後者を見落とし、
# 満充電後の西屋根 PV を L2 で吸わず SCC の効果を過大評価した。2026-11-30 は PV 8.05kWh のうち
# 実測の PV 充電は 3.4kWh）。L2 は実測充電を参照せず、西屋根 PV の配分規則
# 「宅内 → 蓄電池 → 売電」（2026-11-22 オーナー確認の実機挙動。主屋根で足りない宅内負荷を
# 西屋根が先に賄い、残りを蓄電池へ、空きが無ければ売電）と SOC の空き容量だけで決める。
# 介入前の実測との比較（実機に空きがあるバケットのみ、Pi の energy_profile_5min）: 2026-08-28〜
# 2026-09-07 の 6 日で合計 −2.2%、2026-11-15〜2026-11-28 の 12 日で合計 −1.4%（日別 −12〜+5%）。
# 介入後の 2026-11-30 は +25.6%（実機が AC 充電で満充電になり PV が逃げた分＝修正対象のバイアス）。
# 期間の開始時とデータが途切れた箇所の SOC は従来どおり実測 nichicon_soc で初期化する
# （_simulate_l2_series_detailed）。介入後の実測 SOC は AC 充電の結果を含むが、効果を小さく見せる側
# （保守的）なので許容し、変えない。
L2_NICHICON_CHARGE_MODEL = "west_roof_pv_house_first"
L2_NICHICON_CHARGE_MODEL_NOTE = (
    "蓄電池の充電は実測の充電電力を参照せず、西屋根PVを 宅内→蓄電池→売電 の順に配分する規則と"
    "SOCの空き容量で決める（SolarChargeControllerがニチコンへAC充電する分・その結果早く"
    "満充電になる分を、SolarChargeControllerなしの試算から除くため、2026-12-02変更）。"
    "期間の開始時とデータが途切れた箇所のSOCは実測値で初期化する。介入前の実測PV充電との差は"
    "合計で−1.4〜−2.2%（日別−12〜+5%）。"
)

# L1S（太陽光＋SolarChargeController、家庭用蓄電池なし試算。DDR §2.2〜§2.3）:
# DELTA 4台の構成。台ごとのS/N・load_shareは公開しない（合計値のみ、DDR §5.6）ため
# 公称容量はここにオーナー値として定数で持つ（コード上は公開してよい、JSON出力には出さない）。
DELTA_UNIT_NOMINAL_WH: dict[str, float] = {
    "u1": 6144.0,  # DELTA2 MAX + エクストラ2
    "u2": 4096.0,  # DELTA2 MAX-S + エクストラ1
    "u3": 2048.0,  # DELTA2 MAX-S
    "u4": 2048.0,  # DELTA3 Plus + エクストラ1
}

# 2026-09-24 較正（QA指摘F6再較正、格子を拡大: η0.86〜0.98/idle0〜60/margin0〜600/
# capacity_factor0.75〜1.00 = 7098通り）: 2026-08-29〜2026-09-22（usable 22日）の実測
# 5分プロファイル・daily_ecoflow_summary（SN→u1〜u4置換済み、非公開データ）を
# calibrate_delta_model.py にreplayさせた「中央値」の出力。
# load_share は台ごとの放電量比（Σdischarge_kwh）から算出（旧DDR §2.3の暫定値から
# u1/u3が入れ替わった。SNとu1〜u4の対応をオーナーの挙げた順で仮定していた旧値は誤りだった
# 可能性がある。実際の容量降順に対する discharge_kwh 比で決め直した値がこちら）。
# 較正メモ: 初回較正(η0.86〜0.94/margin0〜400/cf0.85〜1.00)ではcharge_efficiency・
# tracking_margin_w・capacity_factorの3つが候補範囲の端に張り付いたため範囲を広げて
# 再較正した。広げた後もcharge_efficiencyだけは依然として上限(0.98)に張り付いている
# （ASSUMED、AC結合インバータの往復効率としては現実的な上限に近いとみられるが、次回較正で
# さらに候補を広げるか要検討）。margin・capacity_factorは範囲内に収まった
# （margin=450、capacity_factor=0.90）。診断「接続中かつ買電中の延べ時間」は
# sim 180.6h/meas 204.5h（誤差 -11.7%、許容±25%以内）。この較正期間(8/29〜9/22)と重なる
# 月のreplayゲート判定はin-sample（同じデータで較正・検証している）。以降の新しい月は
# out-of-sample。前半/後半（各11日、8/29〜9/10・9/11〜9/22）に分割した交差検証では
# 両方向ともゲート合格（前半 ac_in+1.2%/buy-0.0%/sell-3.1%、後半 ac_in-1.5%/buy+0.7%/
# sell+2.6%、VERIFIED）。同一単価で揃えたL1S−L1の差は前半-157.8円/後半-265.3円で、
# 半期間での差は約107円/11日（L1Sの経済性は半期間でもマイナス側＝有利のまま安定していた。
# 実行済みスクリプトはscripts/blog-metrics/内、非公開データはscratch。標準出力を引用）。
_DELTA_MODEL_CAPACITY_FACTOR = 0.90
_DELTA_MODEL_LOAD_SHARE = {"u1": 0.183, "u2": 0.420, "u3": 0.220, "u4": 0.177}
_DELTA_MODEL_CHARGE_EFFICIENCY = 0.98
_DELTA_MODEL_DISCHARGE_EFFICIENCY = 0.98
_DELTA_MODEL_IDLE_W = 25.0
_DELTA_MODEL_TRACKING_MARGIN_W = 450.0
_DELTA_MODEL_MAX_CHARGE_W = 1400.0  # ecoflow_device.max_charging_speed_w の本番値（オーナー値、全台同一）
DELTA_MODEL_CALIBRATED_ON: str | None = "2026-09-24"
DELTA_MODEL_SOURCE_NOTE = (
    "2026-09-24較正（再較正、候補範囲拡大）: 2026-08-29〜2026-09-22の実測(22日)を "
    "calibrate_delta_model.py（格子探索7098通り、η0.86〜0.98/idle0〜60/margin0〜600/"
    "capacity_factor0.75〜1.00）にreplayさせた中央値。charge_efficiencyは依然として"
    "候補範囲の上限(0.98)に張り付いており、真の最適値が範囲外の可能性がある"
    "（次回較正でさらに候補を広げて再確認予定）。この較正期間と重なる月のreplayゲートは"
    "in-sample、それ以降の月はout-of-sample。"
)


def _build_default_delta_fleet_params() -> delta_model.DeltaFleetParams:
    units = tuple(
        delta_model.DeltaUnitSpec(
            name=name,
            kind="delta3" if name == "u4" else "delta2",
            capacity_wh=nominal_wh * _DELTA_MODEL_CAPACITY_FACTOR,
            load_share=_DELTA_MODEL_LOAD_SHARE[name],
            max_charge_w=_DELTA_MODEL_MAX_CHARGE_W,
        )
        for name, nominal_wh in DELTA_UNIT_NOMINAL_WH.items()
    )
    return delta_model.DeltaFleetParams(
        units=units,
        charge_efficiency=_DELTA_MODEL_CHARGE_EFFICIENCY,
        discharge_efficiency=_DELTA_MODEL_DISCHARGE_EFFICIENCY,
        idle_w=_DELTA_MODEL_IDLE_W,
        tracking_margin_w=_DELTA_MODEL_TRACKING_MARGIN_W,
    )


DEFAULT_DELTA_FLEET_PARAMS = _build_default_delta_fleet_params()

# L1S replay の較正ゲート許容差（DDR §3.3）。相対誤差 OR 1日あたり絶対誤差のどちらかを
# 満たせば合格。売電が絶対値小さい月があるため絶対誤差の下駄を必ず用意する。
L1S_REPLAY_TOLERANCE: dict[str, dict[str, float]] = {
    "ac_in": {"pct": 5.0, "abs_kwh_per_day": 0.5},
    "buy": {"pct": 10.0, "abs_kwh_per_day": 0.5},
    "sell": {"pct": 5.0, "abs_kwh_per_day": 0.5},
}

# オーナー承認機能・2026-09-06（データ再生成 #5）: 退避済みCSV(archive_csv)は単純平均集計で
# power_history由来チャンネルに約+4.1%の既知バイアスがある（DDR §5-C）。Pi側実装
# (energy_profile_5min, V1.00.059) 投入後は --profile-source で明示的に上書きする。
DEFAULT_PROFILE_SOURCE_LABEL = "archive_csv_simple_avg（暫定）"

# 5分プロファイルの列名エイリアス。energy_profile_5min（Pi側・実装済み、V1.00.059。
# EnergyProfile5MinAggregatorがdt加重(ゼロ次ホールド)で集計、DDR §5-C追記参照）のカラム名を
# 正とし、退避済みCSV（energy-archive/solarchgctl/profile_5min/*.csv、実装前の簡易集計で
# +4.1%バイアスあり、DDR §5-C参照）の列名も受け付ける。
COLUMN_ALIASES: dict[str, str] = {
    "bucket_at": "bucket_at", "bucket": "bucket_at",
    "solar_w": "solar_w",
    "buy_w": "buy_w",
    "sell_w": "sell_w",
    "nichicon_pv_w": "nichicon_pv_w",
    "nichicon_battery_w": "nichicon_battery_w",
    "nichicon_soc": "nichicon_soc",
    "eco_ac_in_w": "eco_ac_in_w",
    "eco_ac_out_w": "eco_ac_out_w",
    "power_n": "power_n", "n_p": "power_n",
    "nichicon_n": "nichicon_n", "n_n": "nichicon_n",
    "ecoflow_n": "ecoflow_n", "n_e": "ecoflow_n",
    # eco_usb_out_w: CSV側にのみ存在。恒等式(DDR §1)に無く、負荷復元には使わない。
}

# 恒等式(DDR §1)の復元に必須のフィールド。ひとつでも欠測ならそのバケットは None。
REQUIRED_LOAD_FIELDS = (
    "solar_w", "buy_w", "sell_w", "nichicon_pv_w", "nichicon_battery_w", "eco_ac_in_w", "eco_ac_out_w",
)


def _round_yen(value: float) -> int:
    """円単位に四捨五入する（ROUND_HALF_UP）。bill_model._round_yen と同じ方式を再利用する
    （売電/買電収入の丸め処理を二重実装しない）。"""
    return bill_model._round_yen(value)


def _to_float(value: str | None, column: str = "", bucket_at: str = "") -> float | None:
    """数値セルをfloatに変換する。変換できない場合は列名とbucket_atを含む例外にする
    （追加テストa: どのバケットのどの列が壊れているか原因追跡できるようにする）。"""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except ValueError as exc:
        raise ValueError(
            f"profile行の数値変換に失敗しました: bucket_at={bucket_at!r} column={column!r} value={value!r}"
        ) from exc


@dataclass
class Bucket:
    bucket_at: str  # 'YYYY-MM-DD HH:MM' localtime
    solar_w: float | None
    buy_w: float | None
    sell_w: float | None
    nichicon_pv_w: float | None
    nichicon_battery_w: float | None
    nichicon_soc: float | None
    eco_ac_in_w: float | None
    eco_ac_out_w: float | None

    @property
    def date_str(self) -> str:
        return self.bucket_at[:10]

    def load_true_w(self) -> float | None:
        """DDR §1 の恒等式。必須フィールドが1つでも欠測なら None（捏造しない）。"""
        for field in REQUIRED_LOAD_FIELDS:
            if getattr(self, field) is None:
                return None
        return (
            self.solar_w + self.nichicon_pv_w - self.nichicon_battery_w
            + self.buy_w - self.sell_w
            + self.eco_ac_out_w - self.eco_ac_in_w
        )


def parse_profile_rows(rows) -> list[Bucket]:
    """csv.DictReader が返す行(dict)のイテラブルを Bucket のリストに変換する。"""
    buckets: list[Bucket] = []
    for row in rows:
        canon: dict[str, str] = {}
        for key, value in row.items():
            canon_key = COLUMN_ALIASES.get(key)
            if canon_key is None:
                continue
            canon[canon_key] = value
        if "bucket_at" not in canon or not canon["bucket_at"]:
            raise KeyError(f"profile行に bucket_at/bucket 列がありません: {row}")
        bucket_at = canon["bucket_at"]
        buckets.append(
            Bucket(
                bucket_at=bucket_at,
                solar_w=_to_float(canon.get("solar_w"), "solar_w", bucket_at),
                buy_w=_to_float(canon.get("buy_w"), "buy_w", bucket_at),
                sell_w=_to_float(canon.get("sell_w"), "sell_w", bucket_at),
                nichicon_pv_w=_to_float(canon.get("nichicon_pv_w"), "nichicon_pv_w", bucket_at),
                nichicon_battery_w=_to_float(canon.get("nichicon_battery_w"), "nichicon_battery_w", bucket_at),
                nichicon_soc=_to_float(canon.get("nichicon_soc"), "nichicon_soc", bucket_at),
                eco_ac_in_w=_to_float(canon.get("eco_ac_in_w"), "eco_ac_in_w", bucket_at),
                eco_ac_out_w=_to_float(canon.get("eco_ac_out_w"), "eco_ac_out_w", bucket_at),
            )
        )
    return buckets


def group_by_date(buckets: list[Bucket]) -> dict[str, list[Bucket]]:
    by_date: dict[str, list[Bucket]] = {}
    for b in buckets:
        by_date.setdefault(b.date_str, []).append(b)
    for d in by_date:
        by_date[d].sort(key=lambda b: b.bucket_at)
    return by_date


def expected_bucket_count(d: date) -> int:
    """その暦日に期待されるバケット数。DAY_BUCKETSは常に288（ローカルタイムのDST無し前提。
    日本にDSTは無いため常に一定）。"""
    return DAY_BUCKETS


# DDR §0既知のノイズ対策（オーナー承認機能・2026-09-06、閾値緩和2026-09-20）:
# nichicon_realtime_history は300秒瞬時値のため、ジッタで5分バケットを1個落とすのは常態
# （DDRの言う「隣接サンプル線形補間」対策そのもの）。1日あたりチャネルごとの欠落が
# INTERPOLATION_MAX_GAP 個以下なら前後の有効値で線形補間して埋める（先頭/末尾の欠落は
# 最近傍値）。それを超える場合は従来どおり当日を不採用にし、捏造しない。
# 2026-09-20オーナー決定: Pi Wi-Fi断（1日4〜6スロット欠落）でin_progressが恒久的に止まる
# 実害が出たため 3→6 に緩和（依然として1チャネルあたり連続でなく合計欠落数での判定）。
INTERPOLATION_MAX_GAP = 6


def _linear_interpolate(values: list[float | None]) -> list[float]:
    """Noneの穴を前後の既知値で線形補間して埋める（先頭/末尾の穴は最近傍値で埋める）。
    全欠測の場合は防御的に0.0で埋める（呼び出し側で事前にゲートしているため通常は
    到達しない）。"""
    n = len(values)
    result: list[float] = list(values)  # type: ignore[assignment]
    known = [i for i, v in enumerate(values) if v is not None]
    if not known:
        return [0.0] * n
    for i in range(0, known[0]):
        result[i] = values[known[0]]
    for i in range(known[-1] + 1, n):
        result[i] = values[known[-1]]
    for a, b in zip(known, known[1:]):
        if b - a <= 1:
            continue
        va, vb = values[a], values[b]
        for i in range(a + 1, b):
            result[i] = va + (vb - va) * (i - a) / (b - a)
    return result


@dataclass
class DayResolution:
    """resolve_day_buckets() の戻り値（QA再レビュー2026-09-06 #6対応）。

    interpolated_values: 補間したチャネル値(欠測セル)の合計数。1バケット行が丸ごと
      欠落していると REQUIRED_LOAD_FIELDS(7)+nichicon_soc(1) = 8 とカウントされる。
    interpolated_slots: 補間が発生した時刻スロット(バケット)の実数。同じスロットで
      複数チャネルが欠けていても1として数える（「補間バケット数」という表記が実際には
      チャネル値数だったため、スロット数を別途持たせて区別する）。
    """

    buckets: list[Bucket] | None
    reason_detail: str | None
    interpolated_values: int
    interpolated_slots: int


def resolve_day_buckets(buckets: list[Bucket] | None, d: date) -> DayResolution:
    """暦日dの5分プロファイルを解決する（オーナー承認機能・2026-09-06、DDR §0既知のノイズ
    対策）。バケット行の欠落（288未満）・行数超過・想定外時刻の行・各チャネルの欠測(None)
    （nichicon_socを含む全チャネル、QA再レビュー #4）を数え、いずれのチャネルも欠落が
    INTERPOLATION_MAX_GAP(6)個以下なら、前後の有効値で線形補間して288バケット全てを埋める
    （先頭/末尾の欠落は最近傍値）。いずれかのチャネルで欠落が7個以上、バケット行数が288を
    超過、想定外時刻のバケットが混入、bucket_atが重複、またはプロファイル自体が無い場合は
    resolution.buckets=None にする（部分的な積算による過小評価を避け、捏造しない）。

    欠落ゼロの日は元のバケット列をそのまま返す（回帰: 既存動作と完全に同じ結果になる）。
    """
    expected = expected_bucket_count(d)
    if not buckets:
        return DayResolution(None, "5分プロファイルデータなし", 0, 0)

    # bucket_at が重複していると、行数は288でも実際には異なる時刻が欠落している
    # （重複分で頭数が水増しされる）。補間の対象外とし従来どおり不採用にする。
    distinct_times = {b.bucket_at for b in buckets}
    if len(distinct_times) != len(buckets):
        duplicated = len(buckets) - len(distinct_times)
        return DayResolution(
            None, f"bucket_at重複 {duplicated}件（実際の時刻種別 {len(distinct_times)}/{expected}）", 0, 0
        )

    # QA再レビュー #5: 行数超過（水増し）は補間の対象外。想定外の時刻（生成スロット集合外）の
    # 行が混入している場合も同様（データ破損の可能性があり、捏造しないため不採用にする）。
    if len(buckets) > expected:
        return DayResolution(None, f"バケット行数超過 {len(buckets)}/{expected}", 0, 0)

    slots: list[str] = []
    cursor = f"{d.isoformat()} 00:00"
    for _ in range(expected):
        slots.append(cursor)
        cursor = _next_bucket_at(cursor, BUCKET_MINUTES)
    slot_set = set(slots)

    off_slot = sorted({b.bucket_at for b in buckets} - slot_set)
    if off_slot:
        return DayResolution(
            None, f"想定外の時刻のバケットが{len(off_slot)}件あります（例: {off_slot[0]}）", 0, 0
        )

    by_time = {b.bucket_at: b for b in buckets}
    channels = REQUIRED_LOAD_FIELDS + ("nichicon_soc",)
    raw: dict[str, list[float | None]] = {ch: [] for ch in channels}
    for slot in slots:
        b = by_time.get(slot)
        for ch in channels:
            raw[ch].append(getattr(b, ch) if b is not None else None)

    # QA再レビュー #4: nichicon_soc も他チャネルと同じ ≤3 ゲートの対象にする
    # （以前は soc の欠落数を集計はしていたが閾値判定・補間数に含めていなかった）。
    gap_counts = {ch: sum(1 for v in raw[ch] if v is None) for ch in channels}
    max_gap = max(gap_counts.values())
    if max_gap == 0:
        return DayResolution(list(buckets), None, 0, 0)  # 完全一致（回帰: 元のリストをそのまま返す）
    if max_gap > INTERPOLATION_MAX_GAP:
        return DayResolution(
            None, f"バケット欠落 最大{max_gap}件/{expected}（許容{INTERPOLATION_MAX_GAP}件を超過）", 0, 0
        )

    interpolated_values = 0
    interpolated_slot_indices: set[int] = set()
    filled: dict[str, list[float]] = {}
    for ch in channels:
        missing_indices = [i for i, v in enumerate(raw[ch]) if v is None]
        if not missing_indices:
            filled[ch] = raw[ch]  # type: ignore[assignment]
            continue
        interpolated_values += len(missing_indices)
        interpolated_slot_indices.update(missing_indices)
        filled[ch] = _linear_interpolate(raw[ch])

    resolved = [
        Bucket(
            bucket_at=slot,
            solar_w=filled["solar_w"][i], buy_w=filled["buy_w"][i], sell_w=filled["sell_w"][i],
            nichicon_pv_w=filled["nichicon_pv_w"][i], nichicon_battery_w=filled["nichicon_battery_w"][i],
            nichicon_soc=filled["nichicon_soc"][i],
            eco_ac_in_w=filled["eco_ac_in_w"][i], eco_ac_out_w=filled["eco_ac_out_w"][i],
        )
        for i, slot in enumerate(slots)
    ]
    return DayResolution(resolved, None, interpolated_values, len(interpolated_slot_indices))


def day_is_usable(buckets: list[Bucket] | None, d: date) -> tuple[bool, str | None]:
    """暦日dの5分プロファイルが（補間を含めて）usableかどうかを判定する。実際の
    （補間済み）バケット列が必要な呼び出し元は resolve_day_buckets を直接使うこと
    （ロジックの二重実装を避けるため、本関数はそちらに委譲する）。"""
    resolution = resolve_day_buckets(buckets, d)
    return resolution.buckets is not None, resolution.reason_detail


def _dt_hours(bucket_minutes: int) -> float:
    return bucket_minutes / 60.0


def resample_buckets(buckets: list[Bucket], bucket_minutes: int) -> list[tuple[float, dict]]:
    """5分バケットを bucket_minutes 単位に平均で再集計する（DDR §5-B「バケット内分割」、
    不確かさ帯計算用）。戻り値は (dt_hours, {field: avg_w}) のリスト。
    5分のときはそのまま1件ずつ返す。"""
    if bucket_minutes <= BUCKET_MINUTES:
        return [
            (
                _dt_hours(BUCKET_MINUTES),
                {
                    "solar_w": b.solar_w, "nichicon_pv_w": b.nichicon_pv_w,
                    "nichicon_battery_w": b.nichicon_battery_w, "buy_w": b.buy_w, "sell_w": b.sell_w,
                    "eco_ac_out_w": b.eco_ac_out_w, "eco_ac_in_w": b.eco_ac_in_w,
                    "nichicon_soc": b.nichicon_soc,
                },
            )
            for b in buckets
        ]
    group_size = bucket_minutes // BUCKET_MINUTES
    fields = (
        "solar_w", "nichicon_pv_w", "nichicon_battery_w", "buy_w", "sell_w",
        "eco_ac_out_w", "eco_ac_in_w", "nichicon_soc",
    )
    out: list[tuple[float, dict]] = []
    for i in range(0, len(buckets), group_size):
        chunk = buckets[i : i + group_size]
        avg = {f: sum(getattr(b, f) for b in chunk) / len(chunk) for f in fields}
        out.append((_dt_hours(BUCKET_MINUTES) * len(chunk), avg))
    return out


@dataclass
class LayerTotals:
    buy_kwh: float
    sell_kwh: float
    max_export_w: float


def simulate_l0(resampled: list[tuple[float, dict]]) -> LayerTotals:
    buy_wh = 0.0
    for dt_h, row in resampled:
        solar = row["solar_w"]
        npv = row["nichicon_pv_w"]
        nb = row["nichicon_battery_w"]
        buy = row["buy_w"]
        sell = row["sell_w"]
        eco_out = row["eco_ac_out_w"]
        eco_in = row["eco_ac_in_w"]
        load = solar + npv - nb + buy - sell + eco_out - eco_in
        buy_wh += load * dt_h
    return LayerTotals(buy_kwh=buy_wh / 1000.0, sell_kwh=0.0, max_export_w=0.0)


def simulate_l1(resampled: list[tuple[float, dict]], pv_ac_efficiency: float) -> LayerTotals:
    """DDR §2.3。太陽光9.4kW全量のみ、蓄電池なし。"""
    buy_wh = 0.0
    sell_wh = 0.0
    max_export = 0.0
    for dt_h, row in resampled:
        solar = row["solar_w"]
        npv = row["nichicon_pv_w"]
        nb = row["nichicon_battery_w"]
        buy = row["buy_w"]
        sell = row["sell_w"]
        eco_out = row["eco_ac_out_w"]
        eco_in = row["eco_ac_in_w"]
        load = solar + npv - nb + buy - sell + eco_out - eco_in
        pv_ac = solar + npv * pv_ac_efficiency
        buy_w = max(0.0, load - pv_ac)
        sell_w = max(0.0, pv_ac - load)
        buy_wh += buy_w * dt_h
        sell_wh += sell_w * dt_h
        max_export = max(max_export, sell_w)
    return LayerTotals(buy_kwh=buy_wh / 1000.0, sell_kwh=sell_wh / 1000.0, max_export_w=max_export)


@dataclass
class L2StepResult:
    """simulate_l2 の1バケット分の内訳（テスト用に公開。QA #6/#7）。

    エネルギー保存則（pv_ac_efficiency=1.0 のとき厳密に成立）:
      pv_total_w − charge_taken_w + buy_w + discharge_w − load_w − sell_w == 0
    """

    load_w: float
    pv_total_w: float  # solar_w + nichicon_pv_w（西屋根PV含む総発電）
    charge_taken_w: float  # 実際に蓄電池へ入った電力（QA #6: 満充電で消えない、QA #7: npv超えない）
    discharge_w: float
    buy_w: float
    sell_w: float
    soc_pct: float  # このバケット処理後のSOC


def _simulate_l2_step(row: dict, dt_h: float, soc_pct: float, pv_ac_efficiency: float) -> L2StepResult:
    solar = row["solar_w"]
    npv = row["nichicon_pv_w"]
    nb = row["nichicon_battery_w"]
    buy = row["buy_w"]
    sell = row["sell_w"]
    eco_out = row["eco_ac_out_w"]
    eco_in = row["eco_ac_in_w"]
    load_w = solar + npv - nb + buy - sell + eco_out - eco_in
    pv_total_w = solar + npv

    # QA #7: 蓄電池が吸えるのは自分のDC結合PV(npv)だけ（AC余剰は吸わない、DDR §0 #3）。
    # L2_NICHICON_CHARGE_MODEL: 実測 nb は使わない（SCC の AC 充電とその帰結を含むため）。
    # 西屋根 PV は「宅内 → 蓄電池 → 売電」の順に配分される実機挙動に従い、主屋根(solar)で
    # 足りない宅内負荷を先に賄い、残りを蓄電池への充電要求にする。
    # 宅内へ回す量は AC 換算（pv_ac_efficiency で割る）で決め、充電と放電が同じバケットで同時に
    # 起きないようにする（不確かさ帯の pv_ac_efficiency=0.95 で効く。効率 0 なら PV は宅内に届かない
    # ので全量を蓄電池へ）。
    house_gap_w = max(0.0, load_w - solar)
    pv_to_house_w = min(npv, house_gap_w / pv_ac_efficiency) if pv_ac_efficiency > 0.0 else 0.0
    requested_charge_w = max(0.0, npv - pv_to_house_w)
    requested_charge_wh = requested_charge_w * dt_h

    # QA #6: SOC残headroomを超える分は受け入れない。受け入れられなかった分は消さず、
    # 通常のPV出力(pv_house_w)として家計負荷・売電側に回す（accepted分のみでSOC/家計を更新）。
    headroom_wh = max(0.0, (100.0 - soc_pct) / 100.0 * BATTERY_CHARGE_KWH_PER_100SOC * 1000.0)
    accepted_wh = min(requested_charge_wh, headroom_wh)
    soc_pct = min(100.0, soc_pct + accepted_wh / (BATTERY_CHARGE_KWH_PER_100SOC * 1000.0) * 100.0)
    charge_taken_w = accepted_wh / dt_h if dt_h > 0 else 0.0

    pv_house_w = solar + max(0.0, npv - charge_taken_w) * pv_ac_efficiency
    residual_w = load_w - pv_house_w

    if residual_w > 0:
        max_energy_from_soc_wh = soc_pct / 100.0 * BATTERY_DISCHARGE_KWH_PER_100SOC * 1000.0
        max_energy_from_power_wh = BATTERY_MAX_DISCHARGE_KW * 1000.0 * dt_h
        e_out_wh = max(0.0, min(residual_w * dt_h, max_energy_from_soc_wh, max_energy_from_power_wh))
        soc_pct = max(0.0, soc_pct - e_out_wh / (BATTERY_DISCHARGE_KWH_PER_100SOC * 1000.0) * 100.0)
        discharge_w = e_out_wh / dt_h if dt_h > 0 else 0.0
        buy_w = residual_w - discharge_w
        sell_w = 0.0
    else:
        discharge_w = 0.0
        buy_w = 0.0
        sell_w = -residual_w

    return L2StepResult(
        load_w=load_w, pv_total_w=pv_total_w, charge_taken_w=charge_taken_w,
        discharge_w=discharge_w, buy_w=buy_w, sell_w=sell_w, soc_pct=soc_pct,
    )


def simulate_l2(
    resampled: list[tuple[float, dict]], pv_ac_efficiency: float, soc_start_pct: float
) -> tuple[LayerTotals, float]:
    """DDR §2.4。太陽光＋ニチコンESS-H2L1、DELTAなし。戻り値: (集計, soc_end_pct)。

    充電電力は西屋根PV(nichicon_pv_w)のうち宅内負荷（主屋根で足りない分）に回らなかった残りを
    採用する（L2_NICHICON_CHARGE_MODEL。実測 nichicon_battery_w は参照しない。AC余剰は吸わない、
    QA #7）。放電は残存負荷(load - pv_house)を
    蓄電池残量・定格出力の範囲で賄う。満充電で受け入れられなかった充電分はエネルギーとして
    消さず pv_house 側に回す（QA #6）。1バケット分の内訳は _simulate_l2_step 参照。
    """
    soc_pct = max(0.0, min(100.0, soc_start_pct))
    buy_wh = 0.0
    sell_wh = 0.0
    max_export = 0.0
    for dt_h, row in resampled:
        step = _simulate_l2_step(row, dt_h, soc_pct, pv_ac_efficiency)
        buy_wh += step.buy_w * dt_h
        sell_wh += step.sell_w * dt_h
        max_export = max(max_export, step.sell_w)
        soc_pct = step.soc_pct

    return LayerTotals(buy_kwh=buy_wh / 1000.0, sell_kwh=sell_wh / 1000.0, max_export_w=max_export), soc_pct


def _next_bucket_at(bucket_at: str, minutes: int) -> str:
    dt = datetime.strptime(bucket_at, "%Y-%m-%d %H:%M") + timedelta(minutes=minutes)
    return dt.strftime("%Y-%m-%d %H:%M")


def _simulate_l2_series_detailed(
    ordered_buckets: list[Bucket], pv_ac_efficiency: float, initial_soc_pct: float
) -> tuple[dict[str, tuple[float, float]], float, float]:
    """時系列順（複数日をまたぐ、単一請求期間内を想定）のバケット列にL2を連続シミュレートし、
    日付ごとの(buy_kwh, sell_kwh)・最終soc_pct・最大逆潮流(max_export_w)を返す
    （オーナー承認機能・2026-09-06: 日次4層系列／2026-09-20: 90%スケール運用で確定月・
    in_progressの主計算にも使うため戻り値にsoc/max_exportを追加）。

    バケット列の5分間隔の連続性が途切れる箇所（欠測日等のギャップ、usableな日だけを
    連結した非連続な日集合を含む）では実測nichicon_socに再アンカーし、不明な期間の
    充放電を捏造しない（ドリフトを蓄積させない）。DDR §2.4の「期間開始時刻の実測socで
    初期化」をギャップ発生のたびにも適用したもの。
    """
    daily_wh: dict[str, list[float]] = {}
    soc_pct = max(0.0, min(100.0, initial_soc_pct))
    prev_bucket_at: str | None = None
    dt_h = _dt_hours(BUCKET_MINUTES)
    max_export = 0.0
    for b in ordered_buckets:
        if prev_bucket_at is not None and b.bucket_at != _next_bucket_at(prev_bucket_at, BUCKET_MINUTES):
            if b.nichicon_soc is not None:
                soc_pct = max(0.0, min(100.0, b.nichicon_soc))
        row = {
            "solar_w": b.solar_w, "nichicon_pv_w": b.nichicon_pv_w, "nichicon_battery_w": b.nichicon_battery_w,
            "buy_w": b.buy_w, "sell_w": b.sell_w, "eco_ac_out_w": b.eco_ac_out_w, "eco_ac_in_w": b.eco_ac_in_w,
        }
        step = _simulate_l2_step(row, dt_h, soc_pct, pv_ac_efficiency)
        entry = daily_wh.setdefault(b.date_str, [0.0, 0.0])
        entry[0] += step.buy_w * dt_h
        entry[1] += step.sell_w * dt_h
        max_export = max(max_export, step.sell_w)
        soc_pct = step.soc_pct
        prev_bucket_at = b.bucket_at
    daily_kwh = {d: (v[0] / 1000.0, v[1] / 1000.0) for d, v in daily_wh.items()}
    return daily_kwh, soc_pct, max_export


def simulate_l2_series(
    ordered_buckets: list[Bucket], pv_ac_efficiency: float, initial_soc_pct: float
) -> dict[str, tuple[float, float]]:
    """日付ごとの(buy_kwh, sell_kwh)のみを返す薄いラッパー（build_daily_layers用）。
    最終soc_pct/max_export_wが必要な呼び出し元は _simulate_l2_series_detailed を直接使う
    （二重実装しない）。"""
    daily_kwh, _soc_end_pct, _max_export = _simulate_l2_series_detailed(
        ordered_buckets, pv_ac_efficiency, initial_soc_pct
    )
    return daily_kwh


@dataclass
class DeltaSeriesResult:
    """_simulate_delta_series の戻り値（DDR §3.2）。"""

    daily_kwh: dict[str, tuple[float, float]]
    max_export_w: float
    boundary_delta_kwh: float
    sim_ac_in_kwh: float
    sim_buy_kwh: float
    sim_sell_kwh: float
    meas_ac_in_kwh: float
    meas_buy_kwh: float
    meas_sell_kwh: float
    unserved_kwh: float
    days: int
    missing_anchor: bool


def _simulate_delta_series(
    ordered_buckets: list[Bucket],
    params: delta_model.DeltaFleetParams,
    soc_anchor_by_date: dict[str, float],
    pv_ac_efficiency: float,
    mode: str,
) -> DeltaSeriesResult:
    """DDR §3.2。DELTA群を時系列順に連続シミュレートする。mode="l1s" は太陽光＋SCC試算の
    PV（蓄電池なし想定）、mode="replay" は実測ニチコン込みの余剰でDELTAを動かし、実測
    eco_ac_in/buy/sellと突き合わせる較正用。最初のバケットと、5分の連続性が切れた箇所
    （L2と同じ判定）で states を soc_anchor_by_date[date] に合わせ直す。その日の値が
    無ければ missing_anchor=True を返し、以降のバケットは処理しない（値を作らない）。"""
    if mode not in ("l1s", "replay"):
        raise ValueError(f"mode は 'l1s' か 'replay' を想定: {mode!r}")

    daily_wh: dict[str, list[float]] = {}
    states: list[delta_model.UnitState] | None = None
    initial_period_soc: float | None = None
    # QA指摘2026-09-24 F10: 期間途中の合わせ直し（欠測ギャップをまたぐ箇所）のたびに
    # 「直前の実際の状態 − 新しいアンカー値」の差をここへ積算する。最終的な
    # boundary_delta_kwh は、これに末尾セグメント分（最終状態−最後に使ったアンカー）を
    # 加えたものになる（従来の「開始アンカー→最終状態」の単一比較だけでは、期間途中で
    # 何度も合わせ直しが起きた月の累積ドリフトを過小評価する）。
    mid_period_boundary_delta_wh = 0.0
    prev_bucket_at: str | None = None
    dt_h = _dt_hours(BUCKET_MINUTES)
    max_export = 0.0
    sim_ac_in_wh = 0.0
    sim_buy_wh = 0.0
    sim_sell_wh = 0.0
    meas_ac_in_wh = 0.0
    meas_buy_wh = 0.0
    meas_sell_wh = 0.0
    unserved_wh = 0.0
    dates_seen: set[str] = set()

    for b in ordered_buckets:
        need_anchor = states is None or (
            prev_bucket_at is not None and b.bucket_at != _next_bucket_at(prev_bucket_at, BUCKET_MINUTES)
        )
        if need_anchor:
            anchor = soc_anchor_by_date.get(b.date_str)
            if anchor is None:
                return DeltaSeriesResult(
                    daily_kwh={}, max_export_w=0.0, boundary_delta_kwh=0.0,
                    sim_ac_in_kwh=0.0, sim_buy_kwh=0.0, sim_sell_kwh=0.0,
                    meas_ac_in_kwh=0.0, meas_buy_kwh=0.0, meas_sell_kwh=0.0,
                    unserved_kwh=0.0, days=0, missing_anchor=True,
                )
            if states is not None:
                # 最初のアンカーではなく、期間途中の合わせ直し（ギャップ）。直前までの
                # 実際の状態と新アンカーとの差を積算する。
                mid_period_boundary_delta_wh += sum(
                    (states[i].soc_pct - anchor) / 100.0 * params.units[i].capacity_wh for i in range(len(states))
                )
            states = delta_model.init_states(params, anchor)
            if initial_period_soc is None:
                initial_period_soc = anchor

        load_w = b.load_true_w()
        delta_load_w = max(0.0, b.eco_ac_out_w or 0.0)
        house_load_w = load_w - delta_load_w
        if mode == "l1s":
            pv_w = b.solar_w + b.nichicon_pv_w * pv_ac_efficiency
        else:
            pv_w = b.solar_w + b.nichicon_pv_w - b.nichicon_battery_w
        surplus_w = pv_w - house_load_w

        step = delta_model.fleet_step(states, params, surplus_w, delta_load_w, dt_h)
        grid_w = house_load_w + step.ac_in_w + step.unserved_w - pv_w
        buy_w = max(0.0, grid_w)
        sell_w = max(0.0, -grid_w)

        entry = daily_wh.setdefault(b.date_str, [0.0, 0.0])
        entry[0] += buy_w * dt_h
        entry[1] += sell_w * dt_h
        max_export = max(max_export, sell_w)
        sim_ac_in_wh += step.ac_in_w * dt_h
        sim_buy_wh += buy_w * dt_h
        sim_sell_wh += sell_w * dt_h
        meas_ac_in_wh += (b.eco_ac_in_w or 0.0) * dt_h
        meas_buy_wh += (b.buy_w or 0.0) * dt_h
        meas_sell_wh += (b.sell_w or 0.0) * dt_h
        unserved_wh += step.unserved_w * dt_h
        dates_seen.add(b.date_str)
        prev_bucket_at = b.bucket_at

    if states is None or initial_period_soc is None:
        return DeltaSeriesResult(
            daily_kwh={}, max_export_w=0.0, boundary_delta_kwh=0.0,
            sim_ac_in_kwh=0.0, sim_buy_kwh=0.0, sim_sell_kwh=0.0,
            meas_ac_in_kwh=0.0, meas_buy_kwh=0.0, meas_sell_kwh=0.0,
            unserved_kwh=0.0, days=0, missing_anchor=False,
        )

    final_boundary_delta_wh = sum(
        (states[i].soc_pct - initial_period_soc) / 100.0 * params.units[i].capacity_wh for i in range(len(states))
    )
    boundary_delta_wh = final_boundary_delta_wh + mid_period_boundary_delta_wh
    daily_kwh = {d: (v[0] / 1000.0, v[1] / 1000.0) for d, v in daily_wh.items()}
    return DeltaSeriesResult(
        daily_kwh=daily_kwh,
        max_export_w=max_export,
        boundary_delta_kwh=boundary_delta_wh / 1000.0,
        sim_ac_in_kwh=sim_ac_in_wh / 1000.0,
        sim_buy_kwh=sim_buy_wh / 1000.0,
        sim_sell_kwh=sim_sell_wh / 1000.0,
        meas_ac_in_kwh=meas_ac_in_wh / 1000.0,
        meas_buy_kwh=meas_buy_wh / 1000.0,
        meas_sell_kwh=meas_sell_wh / 1000.0,
        unserved_kwh=unserved_wh / 1000.0,
        days=len(dates_seen),
        missing_anchor=False,
    )


def _pct_error(sim_kwh: float, meas_kwh: float) -> float:
    if meas_kwh == 0.0:
        return 0.0 if abs(sim_kwh) < 1e-9 else (100.0 if sim_kwh > 0 else -100.0)
    return (sim_kwh - meas_kwh) / meas_kwh * 100.0


def _within_tolerance(sim_kwh: float, meas_kwh: float, days: int, tolerance: dict[str, float]) -> bool:
    if days <= 0:
        return False
    diff = abs(sim_kwh - meas_kwh)
    abs_ok = diff <= tolerance["abs_kwh_per_day"] * days
    pct_ok = abs(_pct_error(sim_kwh, meas_kwh)) <= tolerance["pct"]
    return abs_ok or pct_ok


def _l1s_replay_check(replay: DeltaSeriesResult) -> tuple[dict, bool]:
    """DDR §3.3。replayの誤差%とゲート合否を返す。"""
    ac_ok = _within_tolerance(replay.sim_ac_in_kwh, replay.meas_ac_in_kwh, replay.days, L1S_REPLAY_TOLERANCE["ac_in"])
    buy_ok = _within_tolerance(replay.sim_buy_kwh, replay.meas_buy_kwh, replay.days, L1S_REPLAY_TOLERANCE["buy"])
    sell_ok = _within_tolerance(replay.sim_sell_kwh, replay.meas_sell_kwh, replay.days, L1S_REPLAY_TOLERANCE["sell"])
    l1s_replay = {
        "ac_in_error_pct": round(_pct_error(replay.sim_ac_in_kwh, replay.meas_ac_in_kwh), 1),
        "buy_error_pct": round(_pct_error(replay.sim_buy_kwh, replay.meas_buy_kwh), 1),
        "sell_error_pct": round(_pct_error(replay.sim_sell_kwh, replay.meas_sell_kwh), 1),
    }
    return l1s_replay, (ac_ok and buy_ok and sell_ok)


def _params_with_overrides(
    base: delta_model.DeltaFleetParams, capacity_factor: float, eta: float, idle_w: float, margin_w: float
) -> delta_model.DeltaFleetParams:
    units = tuple(
        dataclass_replace(u, capacity_wh=DELTA_UNIT_NOMINAL_WH[u.name] * capacity_factor) for u in base.units
    )
    return dataclass_replace(
        base, units=units, charge_efficiency=eta, discharge_efficiency=eta, idle_w=idle_w, tracking_margin_w=margin_w
    )


def _l1s_param_variants(base: delta_model.DeltaFleetParams) -> dict[str, delta_model.DeltaFleetParams]:
    """DDR §5.4の楽観/悲観。2026-09-24較正（calibrate_delta_model.py、DELTA_MODEL_CALIBRATED_ON
    参照）で、ゲート合格した格子探索の組の中でL1Sの電気代が最小・最大になった実際の組に
    置き換え済み（較正前は§5.4の暫定の相対倍率だった）。"""
    if DELTA_MODEL_CALIBRATED_ON is not None:
        # 2026-09-24再較正の出力（calibrate_delta_model.py、格子拡大後、2026-08-29〜2026-09-22、
        # gate_passing=936通り中、cost_ofはl1sモードで選定。QA指摘2026-09-24 F6）。
        # 悲観側（idle20/margin600/cf0.75/η0.86）はL1S電気代がL1を上回りうる
        # （較正期間実測: 5,954.34円 > L1の5,867.50円、VERIFIED）。
        optimistic = _params_with_overrides(base, capacity_factor=1.00, eta=0.96, idle_w=15.0, margin_w=200.0)
        pessimistic = _params_with_overrides(base, capacity_factor=0.75, eta=0.86, idle_w=20.0, margin_w=600.0)
        return {"central": base, "optimistic": optimistic, "pessimistic": pessimistic}

    # 較正前の暫定フォールバック（DDR §5.4）: 楽観=容量大・効率高・待機小・マージン小
    # （＝系統から買う分が少なく有利）、悲観はその逆。
    def scaled_units(capacity_mult: float) -> tuple[delta_model.DeltaUnitSpec, ...]:
        return tuple(dataclass_replace(u, capacity_wh=u.capacity_wh * capacity_mult) for u in base.units)

    optimistic = dataclass_replace(
        base,
        units=scaled_units(1.10),
        charge_efficiency=min(0.97, base.charge_efficiency + 0.03),
        discharge_efficiency=min(0.97, base.discharge_efficiency + 0.03),
        idle_w=base.idle_w * 0.7,
        tracking_margin_w=max(0.0, base.tracking_margin_w - 100.0),
    )
    pessimistic = dataclass_replace(
        base,
        units=scaled_units(0.90),
        charge_efficiency=max(0.0, base.charge_efficiency - 0.03),
        discharge_efficiency=max(0.0, base.discharge_efficiency - 0.03),
        idle_w=base.idle_w * 1.3,
        tracking_margin_w=base.tracking_margin_w + 100.0,
    )
    return {"central": base, "optimistic": optimistic, "pessimistic": pessimistic}


def _l1s_uncertainty(
    ordered_buckets: list[Bucket],
    soc_map: dict[str, float],
    scale_factor: float,
    tariff: dict,
    billing_month: str,
    sell_fit: float,
    buy_price: float,
) -> dict:
    """DDR §5.4。pv_ac_efficiency{1.00,0.95} × パラメータ{悲観,中央,楽観}の6通りのmin/max。
    境界のSOCドリフト（中央×1.00のboundary_delta_kwh）で帯を補正する。"""
    variants = _l1s_param_variants(DEFAULT_DELTA_FLEET_PARAMS)
    costs: list[int] = []
    boundary_kwh_central = None
    for pv_eff in (1.00, 0.95):
        for name, params in variants.items():
            series = _simulate_delta_series(ordered_buckets, params, soc_map, pv_ac_efficiency=pv_eff, mode="l1s")
            if series.missing_anchor:
                continue
            buy_kwh = sum(v[0] for v in series.daily_kwh.values()) * scale_factor
            sell_kwh = sum(v[1] for v in series.daily_kwh.values()) * scale_factor
            bill = bill_model.compute_bill(tariff, buy_kwh, billing_month)
            costs.append(bill.total_yen - _round_yen(sell_kwh * sell_fit))
            if name == "central" and pv_eff == 1.00:
                boundary_kwh_central = series.boundary_delta_kwh
    if not costs:
        return {}
    cost_min, cost_max = min(costs), max(costs)
    if boundary_kwh_central:
        if boundary_kwh_central > 0:
            cost_min -= _round_yen(boundary_kwh_central * sell_fit)
        else:
            cost_max += _round_yen(abs(boundary_kwh_central) * buy_price)
    return {"net_cost_fit_yen_min": cost_min, "net_cost_fit_yen_max": cost_max}


def _l1s_model_params_dict() -> dict:
    """DDR §5.6。台ごとの値・load_shareは出さず合計値のみ（オーナー決定）。"""
    capacity_kwh_nominal = sum(DELTA_UNIT_NOMINAL_WH.values()) / 1000.0
    capacity_kwh_effective = sum(u.capacity_wh for u in DEFAULT_DELTA_FLEET_PARAMS.units) / 1000.0
    return {
        # QA指摘2026-09-24 F8: 汎用キー"units"は将来の台別出力（配列化）を素通しさせる
        # allowlistの穴になりうるため、台数だけを表すことが明確な"unit_count"に改名する。
        "unit_count": len(DEFAULT_DELTA_FLEET_PARAMS.units),
        "capacity_kwh_nominal": round(capacity_kwh_nominal, 3),
        "capacity_kwh_effective": round(capacity_kwh_effective, 3),
        "charge_efficiency": DEFAULT_DELTA_FLEET_PARAMS.charge_efficiency,
        "discharge_efficiency": DEFAULT_DELTA_FLEET_PARAMS.discharge_efficiency,
        "idle_w_per_unit": DEFAULT_DELTA_FLEET_PARAMS.idle_w,
        "tracking_margin_w": DEFAULT_DELTA_FLEET_PARAMS.tracking_margin_w,
        "speedup_threshold_w": DEFAULT_DELTA_FLEET_PARAMS.speedup_threshold_w,
        "full_soc_pct": DEFAULT_DELTA_FLEET_PARAMS.full_on_pct,
        "emergency_soc_pct": DEFAULT_DELTA_FLEET_PARAMS.emergency_on_pct,
        "emergency_exit_soc_pct": DEFAULT_DELTA_FLEET_PARAMS.emergency_off_pct,
        "replay_tolerance_ac_in_pct": L1S_REPLAY_TOLERANCE["ac_in"]["pct"],
        "replay_tolerance_buy_pct": L1S_REPLAY_TOLERANCE["buy"]["pct"],
        "replay_tolerance_sell_pct": L1S_REPLAY_TOLERANCE["sell"]["pct"],
        "calibrated_on": DELTA_MODEL_CALIBRATED_ON,
        "_source": DELTA_MODEL_SOURCE_NOTE,
    }


def daily_layer_dict(
    available: bool,
    buy_kwh: float | None = None,
    sell_kwh: float | None = None,
    buy_price_yen_per_kwh: float | None = None,
    sell_price_fit: float | None = None,
    sell_price_post_fit: float | None = None,
    extra: dict | None = None,
) -> dict:
    """日次レイヤー内訳（オーナー承認機能・2026-09-06）。月次の compute_bill（段階制・容量
    拠出金込み）とは異なり、per_kwh_only（買電単価×kWh − 売電単価×kWh）の概算にする
    （容量拠出金・段階は暦日に按分できないため）。available:false は金額キーを持たない
    （既存の unavailable_layer/available_layer と同じ規約）。"""
    if not available:
        return {"available": False}
    net_fit = _round_yen(buy_kwh * buy_price_yen_per_kwh - sell_kwh * sell_price_fit)
    net_post_fit = _round_yen(buy_kwh * buy_price_yen_per_kwh - sell_kwh * sell_price_post_fit)
    d = {
        "available": True,
        "buy_kwh": round(buy_kwh, 3),
        "sell_kwh": round(sell_kwh, 3),
        "net_cost_fit_yen": net_fit,
        "net_cost_post_fit_yen": net_post_fit,
    }
    if extra:
        d.update(extra)
    return d


def eco_balance_warning(buckets: list[Bucket]) -> str | None:
    """DDR §5-E。EcoFlow収支（in >= out がほぼ常に成立するはず）の異常を検出する。"""
    in_wh = sum((b.eco_ac_in_w or 0.0) * _dt_hours(BUCKET_MINUTES) for b in buckets)
    out_wh = sum((b.eco_ac_out_w or 0.0) * _dt_hours(BUCKET_MINUTES) for b in buckets)
    if out_wh > in_wh * 1.02:
        return f"EcoFlow収支異常: out={out_wh / 1000:.2f}kWh > in={in_wh / 1000:.2f}kWh"
    return None


def unavailable_layer(kind: str, reason: dict | None, extra: dict | None = None) -> dict:
    """QA #7: 「available:false の層は金額キーを持たない」形を1箇所に固定する。
    L0〜L3すべての unavailable 構築箇所はこの関数を経由する。

    reason は bill_model.reason() と同型の {reason_code, reason_label, reason_detail}
    （読者向けQAレビュー対応、2026-09-06）。reason_detail は内部ファイル名・キー名を含み
    うるため、UI側は reason_label のみを表示し reason_detail は title 属性等に限定する。
    """
    d = {"kind": kind, "available": False, "unavailable_reason": reason}
    if extra:
        d.update(extra)
    return d


def available_layer(
    kind: str,
    buy_kwh: float,
    sell_kwh: float,
    bill_dict: dict,
    net_cost_fit_yen: float,
    net_cost_post_fit_yen: float,
    extra: dict | None = None,
) -> dict:
    """QA #7: 「available:true の層」の形を1箇所に固定する。L0〜L2(compute_bill経由)と
    L3(bill_model.build_month_record経由)の両方がこの関数を通る。"""
    d = {
        "kind": kind,
        "available": True,
        "buy_kwh": round(buy_kwh, 3),
        "sell_kwh": round(sell_kwh, 3),
        "bill": bill_dict,
        "net_cost_fit_yen": net_cost_fit_yen,
        "net_cost_post_fit_yen": net_cost_post_fit_yen,
    }
    if extra:
        d.update(extra)
    return d


def layer_dict(
    kind: str,
    available: bool,
    buy_kwh: float | None,
    sell_kwh: float | None,
    tariff: dict,
    billing_month: str,
    sell_price_yen_per_kwh: float,
    sell_post_fit_price: float,
    unavailable_reason: dict | None = None,
    extra: dict | None = None,
) -> dict:
    """L0/L1/L2 用の薄いラッパー: compute_bill を呼んで available_layer/unavailable_layer を
    組み立てる（料金計算ロジックを二重実装しない）。"""
    if not available:
        return unavailable_layer(kind, unavailable_reason, extra)
    bill = bill_model.compute_bill(tariff, buy_kwh, billing_month)
    sell_revenue_fit = _round_yen(sell_kwh * sell_price_yen_per_kwh)
    sell_revenue_post_fit = _round_yen(sell_kwh * sell_post_fit_price)
    return available_layer(
        kind, buy_kwh, sell_kwh, bill.to_dict(),
        bill.total_yen - sell_revenue_fit, bill.total_yen - sell_revenue_post_fit, extra,
    )


def _format_missing_ranges(missing_days: list[str]) -> str:
    """欠測日のリストを連続区間に圧縮して読みやすくする（QA #4）。
    例: ['2026-08-02',...,'2026-08-26'] → '2026-08-02〜2026-08-26'。"""
    if not missing_days:
        return ""
    dates = [date.fromisoformat(d) for d in sorted(missing_days)]
    ranges: list[tuple[date, date]] = []
    start = prev = dates[0]
    for d in dates[1:]:
        if (d - prev).days == 1:
            prev = d
            continue
        ranges.append((start, prev))
        start = prev = d
    ranges.append((start, prev))
    parts = [s.isoformat() if s == e else f"{s.isoformat()}〜{e.isoformat()}" for s, e in ranges]
    return "、".join(parts)


def _missing_days_detail(missing_days: list[str], total_days: int) -> str:
    return f"5分プロファイル欠測 {len(missing_days)}/{total_days}日（{_format_missing_ranges(missing_days)}）"


def _missing_days_reason(missing_days: list[str], total_days: int) -> dict:
    """QA読者向け対応（2026-09-06）: 全日欠測（プロファイル自体が無い）と一部欠測を
    reason_code で区別する（profile_missing vs period_incomplete）。QA再レビュー #14:
    period_incomplete は5分プロファイル由来の欠落であり、bill_model.py の daily_missing
    （daily.jsonのセンサー日次欠測）と混同しないよう label を「5分プロファイル欠落」にする
    （daily_missing側は「計測データ欠測」のまま）。"""
    detail = _missing_days_detail(missing_days, total_days)
    if len(missing_days) >= total_days:
        return bill_model.reason(bill_model.REASON_CODE_PROFILE_MISSING, "5分プロファイル未取得", detail)
    return bill_model.reason(
        bill_model.REASON_CODE_PERIOD_INCOMPLETE, f"5分プロファイル欠落（{len(missing_days)}日）", detail
    )


def _ecoflow_soc_missing_reason(detail: str) -> dict:
    """DDR §5.1: L1Sが unavailable になる理由2（合わせ直しに使うSOCが無い）。"""
    return bill_model.reason(bill_model.REASON_CODE_ECOFLOW_SOC_MISSING, "ポータブル電源の記録が不足", detail)


def _l1s_model_check_failed_reason(l1s_replay: dict) -> dict:
    """DDR §5.1: L1Sが unavailable になる理由3（replayが許容差外）。"""
    detail = (
        f"replay誤差: AC入力{l1s_replay['ac_in_error_pct']}% "
        f"買電{l1s_replay['buy_error_pct']}% 売電{l1s_replay['sell_error_pct']}%"
    )
    return bill_model.reason(bill_model.REASON_CODE_L1S_MODEL_CHECK_FAILED, "試算モデルの検証で誤差が大きかった期間", detail)


def _compute_l1s_for_period(
    ordered_buckets: list[Bucket], ecoflow_soc_by_date: dict[str, float] | None
) -> tuple[DeltaSeriesResult, dict | None, bool, dict | None]:
    """DDR §3.2〜§3.3。l1s系列とreplay系列の両方を実行し、
    (l1s系列, l1s_replay辞書|None, ゲート合格か, unavailable理由|None) を返す。"""
    soc_map = ecoflow_soc_by_date or {}
    l1s_series = _simulate_delta_series(
        ordered_buckets, DEFAULT_DELTA_FLEET_PARAMS, soc_map, pv_ac_efficiency=1.00, mode="l1s"
    )
    if l1s_series.missing_anchor:
        return l1s_series, None, False, _ecoflow_soc_missing_reason("ecoflow_daily の合わせ直し用SOCがありません")
    replay_series = _simulate_delta_series(
        ordered_buckets, DEFAULT_DELTA_FLEET_PARAMS, soc_map, pv_ac_efficiency=1.00, mode="replay"
    )
    if replay_series.missing_anchor:
        return l1s_series, None, False, _ecoflow_soc_missing_reason("ecoflow_daily の合わせ直し用SOCがありません")
    l1s_replay, gate_ok = _l1s_replay_check(replay_series)
    reason = None if gate_ok else _l1s_model_check_failed_reason(l1s_replay)
    return l1s_series, l1s_replay, gate_ok, reason


def _day_exclusion_entry(d_str: str, day_buckets: list[Bucket] | None) -> dict:
    """暦日1日分の除外理由（オーナー決定2026-09-20、90%スケール運用の excluded_dates 用）。
    全日欠測（プロファイル自体が無い）と部分欠損（補間上限INTERPOLATION_MAX_GAP超過・
    bucket_at重複・行数異常等、resolve_day_buckets が None を返す理由の詳細は問わない）を
    reason_code/reason_label のみで区別する（内部ファイル名等を含むreason_detailは持たせない。
    開示表は日付のみを表示しreason_labelをホバーで見せる想定）。"""
    if not day_buckets:
        return {
            "date": d_str,
            "reason_code": bill_model.REASON_CODE_PROFILE_MISSING,
            "reason_label": "5分プロファイル未取得",
        }
    return {
        "date": d_str,
        "reason_code": bill_model.REASON_CODE_PERIOD_INCOMPLETE,
        "reason_label": "5分プロファイル欠落",
    }


def build_month_layers(
    tariff: dict,
    billing_month: str,
    daily_by_date: dict,
    official_sell_by_month: dict,
    official_buy_by_month: dict,
    profile_by_date: dict[str, list[Bucket]],
    *,
    ecoflow_soc_by_date: dict[str, float] | None = None,
    allow_provisional_tariff: bool = False,
) -> dict:
    """1請求期間分のレイヤーレコードを組み立てる（L0/L1/L1S/L2/L3）。層ごとに
    available/unavailable_reason を持つため、
    呼び出し側(build_layers)は「1つも available が無い月」だけを excluded_months に回す
    （QA #4: 除外理由を層ごとに具体化するため、本関数は常にレコードを返す）。

    allow_provisional_tariff=True（追補2026-09-26「速報＋改訂」方式、build_layers の
    preliminary_months 用）のときだけ、billing_month の単価が未確定でも
    bill_model.resolve_effective_tariff で直近確定月の単価を暫定適用してから計算する。
    その場合は戻り値に tariff_provisional/tariff_source_month（build_in_progress と同型）を
    追加する。既定値 False では暫定単価にフォールバックしない既存方針（確定表示に暫定単価を
    混ぜない）を維持し、戻り値の形も従来と完全に同一のまま変えない。"""
    tariff_provisional = False
    tariff_source_month = None
    if allow_provisional_tariff:
        tariff, tariff_provisional, tariff_source_month = bill_model.resolve_effective_tariff(tariff, billing_month)

    meter_read_day = tariff["meter_read_day"]
    start, end = bill_model.billing_period(billing_month, meter_read_day)
    total_days = (end - start).days + 1

    sell_fit = tariff["sell_price_yen_per_kwh"]["fit"]
    sell_post_fit = tariff["sell_price_yen_per_kwh"]["post_fit_assumed_for_readers"]

    # --- L3（実測）: bill_model の共通ロジックをそのまま再利用（二重実装しない） ---
    l3_record = None
    try:
        l3_record = bill_model.build_month_record(
            tariff, daily_by_date, billing_month, official_sell_by_month, official_buy_by_month, daily_load_by_date=None
        )
    except KeyError as exc:
        l3_record = {
            "billing_month": billing_month,
            "excluded": True,
            **bill_model.reason(bill_model.REASON_CODE_TARIFF_MISSING, "料金表の設定が不足しています", str(exc)),
        }

    if l3_record["excluded"]:
        l3_layer = unavailable_layer(
            "measured",
            bill_model.reason(l3_record["reason_code"], l3_record["reason_label"], l3_record["reason_detail"]),
        )
    else:
        bill_actual = l3_record["bill_actual"]
        l3_layer = available_layer(
            "measured",
            bill_actual["buy_kwh"],
            l3_record["sell_kwh_official"] if l3_record["sell_kwh_official"] is not None else l3_record["sell_kwh"],
            bill_actual,
            bill_actual["total_yen"] - l3_record["sell_revenue_fit_yen"],
            bill_actual["total_yen"] - l3_record["sell_revenue_post_fit_yen"],
            extra={"buy_source": l3_record["buy_source"], "sell_source": l3_record["sell_source"]},
        )

    # --- L0/L1/L2（推定）: usable日が請求期間の90%未満ならunavailable、90%以上なら
    # usableな日（連続でなくてよい）のみで按分・月額換算する（オーナー決定2026-09-20、
    # MONTH_USABLE_FRACTION_THRESHOLD参照） ---
    days_in_period = [start + timedelta(days=i) for i in range(total_days)]
    excluded_dates: list[dict] = []
    usable_day_buckets: dict[str, list[Bucket]] = {}
    month_interpolated_buckets = 0
    month_interpolated_slots = 0
    for d in days_in_period:
        d_str = d.isoformat()
        day_buckets = profile_by_date.get(d_str)
        resolution = resolve_day_buckets(day_buckets, d)
        if resolution.buckets is None:
            excluded_dates.append(_day_exclusion_entry(d_str, day_buckets))
        else:
            usable_day_buckets[d_str] = resolution.buckets
            month_interpolated_buckets += resolution.interpolated_values
            month_interpolated_slots += resolution.interpolated_slots

    days_usable = len(usable_day_buckets)
    coverage = (days_usable / total_days) if total_days else 0.0

    if coverage < MONTH_USABLE_FRACTION_THRESHOLD:
        reason = _missing_days_reason([e["date"] for e in excluded_dates], total_days)
        l0_layer = unavailable_layer("estimated", reason)
        l1_layer = unavailable_layer("estimated", reason)
        l1s_layer = unavailable_layer("estimated", reason)  # DDR §5.1 理由1: L1がunavailableならL1Sも同じ理由
        l2_layer = unavailable_layer("estimated", reason)
        l1s_replay = None
        uncertainty: dict = {}
        boundary_storage_kwh = None
        max_export_w = None
        eco_warning = None
    else:
        ordered_buckets: list[Bucket] = []
        for d_str in sorted(usable_day_buckets):
            ordered_buckets.extend(usable_day_buckets[d_str])
        ordered_buckets.sort(key=lambda b: b.bucket_at)
        resampled5 = resample_buckets(ordered_buckets, BUCKET_MINUTES)

        l0_totals = simulate_l0(resampled5)
        l1_totals = simulate_l1(resampled5, pv_ac_efficiency=1.00)
        soc_start_pct = ordered_buckets[0].nichicon_soc if ordered_buckets[0].nichicon_soc is not None else 0.0
        # usableな日が非連続な場合でもギャップで実測socに再アンカーするため、単発ではなく
        # 系列版(_simulate_l2_series_detailed)を使う（DDR「L2のSOCは連続しない箇所では
        # 実測SOCに再アンカーする」、build_in_progressと同じ扱い）。
        l2_daily, soc_end_pct, l2_max_export = _simulate_l2_series_detailed(
            ordered_buckets, pv_ac_efficiency=1.00, initial_soc_pct=soc_start_pct
        )
        l2_totals = LayerTotals(
            buy_kwh=sum(v[0] for v in l2_daily.values()),
            sell_kwh=sum(v[1] for v in l2_daily.values()),
            max_export_w=l2_max_export,
        )

        # L1S（太陽光＋SolarChargeController、家庭用蓄電池なし試算。DDR §3.2〜§3.3）: L1/L2と
        # 同じusable日集合をDELTA群モデルでシミュレートし、replayで実測と突き合わせる。
        l1s_series, l1s_replay, l1s_gate_ok, l1s_unavail_reason = _compute_l1s_for_period(
            ordered_buckets, ecoflow_soc_by_date
        )
        l1s_totals = LayerTotals(
            buy_kwh=sum(v[0] for v in l1s_series.daily_kwh.values()),
            sell_kwh=sum(v[1] for v in l1s_series.daily_kwh.values()),
            max_export_w=l1s_series.max_export_w,
        )

        is_full = days_usable == total_days
        estimation = "full" if is_full else "scaled"
        scale_factor = (total_days / days_usable) if days_usable else 0.0
        common_extra = {
            "estimation": estimation,
            "days_usable": days_usable,
            "days_total": total_days,
            "scale_factor": round(scale_factor, 4),
            "excluded_dates": excluded_dates,
        }

        max_export_w = max(l1_totals.max_export_w, l2_totals.max_export_w)
        if max_export_w > MAX_EXPORT_WARN_W:
            print(
                f"layer_model.py: {billing_month} の最大逆潮流推定 {max_export_w:.0f}W が {MAX_EXPORT_WARN_W}W を超えています",
                file=sys.stderr,
            )
        eco_warning = eco_balance_warning(ordered_buckets)
        if eco_warning:
            print(f"layer_model.py: {billing_month}: {eco_warning}", file=sys.stderr)

        boundary_storage_kwh = {
            "nichicon_soc_start_pct": round(soc_start_pct, 1),
            "nichicon_soc_end_pct": round(soc_end_pct, 1),
        }

        try:
            l0_layer = layer_dict(
                "estimated", True, l0_totals.buy_kwh * scale_factor, l0_totals.sell_kwh * scale_factor,
                tariff, billing_month, sell_fit, sell_post_fit, extra=dict(common_extra),
            )
            l1_layer = layer_dict(
                "estimated", True, l1_totals.buy_kwh * scale_factor, l1_totals.sell_kwh * scale_factor,
                tariff, billing_month, sell_fit, sell_post_fit, extra=dict(common_extra),
            )
            l2_layer = layer_dict(
                "estimated", True, l2_totals.buy_kwh * scale_factor, l2_totals.sell_kwh * scale_factor,
                tariff, billing_month, sell_fit, sell_post_fit,
                extra={
                    **common_extra,
                    "soc_start_pct": round(soc_start_pct, 1), "soc_end_pct": round(soc_end_pct, 1),
                },
            )
            if l1s_gate_ok:
                l1s_layer = layer_dict(
                    "estimated", True, l1s_totals.buy_kwh * scale_factor, l1s_totals.sell_kwh * scale_factor,
                    tariff, billing_month, sell_fit, sell_post_fit, extra=dict(common_extra),
                )
            else:
                l1s_layer = unavailable_layer("estimated", l1s_unavail_reason)

            # 不確かさ帯: バケット5/15/30分 × pv_ac_efficiency 1.00/0.95 の組み合わせでL1/L2を
            # 再計算する（DDR §0既知のノイズ: max(0,・)は凸なのでバケットを粗くするほど
            # Jensenバイアスでbuy/sellが両方かさ上げされる）。scaled月はここもscale_factorを
            # 適用してから請求額換算する（ヘッドライン値と同じ土俵の範囲にする）。単発の
            # simulate_l2（系列版のギャップ再アンカーを使わない簡略版）のままで十分な精度の
            # 近似レンジのため、ここだけは既存どおり単純化を維持する。
            l1_costs = []
            l2_costs = []
            for bucket_minutes in (5, 15, 30):
                resampled = resample_buckets(ordered_buckets, bucket_minutes)
                for eff in (1.00, 0.95):
                    l1_t = simulate_l1(resampled, pv_ac_efficiency=eff)
                    l1_bill = bill_model.compute_bill(tariff, l1_t.buy_kwh * scale_factor, billing_month)
                    l1_costs.append(l1_bill.total_yen - _round_yen(l1_t.sell_kwh * scale_factor * sell_fit))
                    l2_t, _ = simulate_l2(resampled, pv_ac_efficiency=eff, soc_start_pct=soc_start_pct)
                    l2_bill = bill_model.compute_bill(tariff, l2_t.buy_kwh * scale_factor, billing_month)
                    l2_costs.append(l2_bill.total_yen - _round_yen(l2_t.sell_kwh * scale_factor * sell_fit))
            uncertainty = {
                "L1": {"net_cost_fit_yen_min": min(l1_costs), "net_cost_fit_yen_max": max(l1_costs)},
                "L2": {"net_cost_fit_yen_min": min(l2_costs), "net_cost_fit_yen_max": max(l2_costs)},
                "note": "バケット5/15/30分 × pv_ac_efficiency 1.00/0.95 の組み合わせでのnet_cost_fit_yenの範囲"
                "（DDR §0既知のノイズ参照）。L1Sの帯はL1S単独のパラメータ不確かさによるもので、"
                "L1とL1Sの帯どうしを引き算して差の帯にすることはできない。",
            }
            if l1s_gate_ok:
                buy_price = bill_model.per_kwh_prices(tariff, billing_month)[0]
                l1s_uncertainty = _l1s_uncertainty(
                    ordered_buckets, ecoflow_soc_by_date or {}, scale_factor, tariff, billing_month, sell_fit, buy_price
                )
                if l1s_uncertainty:
                    uncertainty["L1S"] = l1s_uncertainty
        except KeyError as exc:
            # 暫定単価を確定月に使わないルールは維持する（resolve_effective_tariffを呼ばない）。
            # 5分プロファイルはusableでもtariff.json側が未確定なら、build_in_progress側の
            # 暫定単価に頼らずunavailableにする（既存のL3側tariff_missing処理と同じ扱い）。
            tariff_reason = bill_model.reason(
                bill_model.REASON_CODE_TARIFF_MISSING, "料金表の設定が不足しています", str(exc)
            )
            l0_layer = unavailable_layer("estimated", tariff_reason)
            l1_layer = unavailable_layer("estimated", tariff_reason)
            l1s_layer = unavailable_layer("estimated", tariff_reason)
            l2_layer = unavailable_layer("estimated", tariff_reason)
            uncertainty = {}

    layers = {"L0": l0_layer, "L1": l1_layer, "L1S": l1s_layer, "L2": l2_layer, "L3": l3_layer}

    record = {
        "billing_month": billing_month,
        "usage_period": {"start": start.isoformat(), "end": end.isoformat(), "days": total_days},
        "coverage": round(coverage, 3),
        "layers": layers,
        "boundary_storage_kwh": boundary_storage_kwh,
        "max_export_w": round(max_export_w, 1) if max_export_w is not None else None,
        "uncertainty": uncertainty,
        "l1s_replay": l1s_replay,
        "interpolated_buckets": month_interpolated_buckets,
        "interpolated_slots": month_interpolated_slots,
    }
    if allow_provisional_tariff:
        record["tariff_provisional"] = tariff_provisional
        record["tariff_source_month"] = tariff_source_month
    return record


def build_daily_load(profile_by_date: dict[str, list[Bucket]]) -> list[dict]:
    """暦日ごとの復元負荷 kWh（bill_model.py の bill_l0_no_solar 用。時間帯粒度は含まない）。
    resolve_day_buckets が解決できない日（欠落が許容量を超える）は load_kwh=None にする
    （捏造しない）。1日INTERPOLATION_MAX_GAPバケットまでの欠落は線形補間して埋める
    （オーナー承認機能・2026-09-06、閾値緩和2026-09-20）。"""
    days = []
    for d_str in sorted(profile_by_date):
        buckets = profile_by_date[d_str]
        d = date.fromisoformat(d_str)
        resolution = resolve_day_buckets(buckets, d)
        if resolution.buckets is None:
            days.append({"date": d_str, "load_kwh": None})
            continue
        load_wh = sum(b.load_true_w() * _dt_hours(BUCKET_MINUTES) for b in resolution.buckets)
        days.append({"date": d_str, "load_kwh": round(load_wh / 1000.0, 3)})
    return days


def build_daily_layers(
    tariff: dict,
    daily_by_date: dict,
    profile_by_date: dict[str, list[Bucket]],
    *,
    ecoflow_soc_by_date: dict[str, float] | None = None,
) -> list[dict]:
    """usableな各日（1日INTERPOLATION_MAX_GAPバケットまでの欠落は resolve_day_buckets が
    線形補間して埋める。オーナー承認機能・2026-09-06、DDR §0既知のノイズ対策）についてL0/L1/L2(推定)と
    L3(センサー実測)の日次buy/sell kWhと円換算(per_kwh_only)を算出する（請求期間が全日
    揃うまで待たず、今ある分（params.profile_since 以降）を見せる）。暦日単位の集計のみで
    時間帯粒度は含まない。
    層ごとに独立して available/unavailable を判定する（1層でも欠ければ他層も隠す、では
    「今ある分を見せたい」という目的に反するため）。
    """
    meter_read_day = tariff["meter_read_day"]
    if not profile_by_date:
        return []

    # 1日INTERPOLATION_MAX_GAPバケットまでの欠落は線形補間して埋める（オーナー承認機能・2026-09-06）。
    resolved_by_date: dict[str, list[Bucket]] = {}
    interpolated_values_by_date: dict[str, int] = {}
    interpolated_slots_by_date: dict[str, int] = {}
    for d_str, buckets in profile_by_date.items():
        resolution = resolve_day_buckets(buckets, date.fromisoformat(d_str))
        if resolution.buckets is not None:
            resolved_by_date[d_str] = resolution.buckets
            interpolated_values_by_date[d_str] = resolution.interpolated_values
            interpolated_slots_by_date[d_str] = resolution.interpolated_slots

    usable_dates = sorted(resolved_by_date)
    if not usable_dates:
        return []

    # L0/L1は状態を持たないため日ごとに独立計算する。
    l0_l1_by_date: dict[str, tuple[LayerTotals, LayerTotals]] = {}
    for d_str in usable_dates:
        buckets = sorted(resolved_by_date[d_str], key=lambda b: b.bucket_at)
        resampled = resample_buckets(buckets, BUCKET_MINUTES)
        l0_l1_by_date[d_str] = (simulate_l0(resampled), simulate_l1(resampled, pv_ac_efficiency=1.0))

    # L2は請求期間ごとにグルーピングして連続シミュレートする（日をまたいで引き継ぐ）。
    first_date = date.fromisoformat(usable_dates[0])
    last_date = date.fromisoformat(usable_dates[-1])
    l2_by_date: dict[str, tuple[float, float]] = {}
    for billing_month in bill_model.list_candidate_billing_months(first_date, last_date):
        p_start, p_end = bill_model.billing_period(billing_month, meter_read_day)
        period_dates = [d for d in usable_dates if p_start.isoformat() <= d <= p_end.isoformat()]
        if not period_dates:
            continue
        ordered_buckets: list[Bucket] = []
        for d_str in period_dates:
            ordered_buckets.extend(resolved_by_date[d_str])
        ordered_buckets.sort(key=lambda b: b.bucket_at)
        initial_soc = ordered_buckets[0].nichicon_soc if ordered_buckets[0].nichicon_soc is not None else 0.0
        l2_by_date.update(simulate_l2_series(ordered_buckets, pv_ac_efficiency=1.0, initial_soc_pct=initial_soc))

    # L1Sも請求期間ごとにグルーピングして連続シミュレートする。その期間のreplayが不合格な
    # 場合は period_dates を daily_kwh に登録しないため、下の.get()がNoneを返しL1Sは
    # 自然にavailable:falseになる（DDR §5.5「期間内の全日をavailable:falseにする」）。
    l1s_by_date: dict[str, tuple[float, float]] = {}
    for billing_month in bill_model.list_candidate_billing_months(first_date, last_date):
        p_start, p_end = bill_model.billing_period(billing_month, meter_read_day)
        period_dates = [d for d in usable_dates if p_start.isoformat() <= d <= p_end.isoformat()]
        if not period_dates:
            continue
        ordered_buckets = []
        for d_str in period_dates:
            ordered_buckets.extend(resolved_by_date[d_str])
        ordered_buckets.sort(key=lambda b: b.bucket_at)
        l1s_series, _l1s_replay, l1s_gate_ok, _reason = _compute_l1s_for_period(ordered_buckets, ecoflow_soc_by_date)
        if l1s_gate_ok:
            l1s_by_date.update(l1s_series.daily_kwh)

    days = []
    for d_str in usable_dates:
        d = date.fromisoformat(d_str)
        billing_month = bill_model.billing_month_for_date(d, meter_read_day)
        try:
            buy_price, sell_fit, sell_post_fit, provisional, source_month = bill_model.per_kwh_prices(
                tariff, billing_month
            )
        except KeyError as exc:
            # QA再レビュー #13: 暫定単価の出典すら無い（まだ1件も確定請求月が無い）場合、
            # 黙って捨てずreason付きでstderrに警告してからその日をスキップする。
            skip_reason = bill_model.reason(
                bill_model.REASON_CODE_TARIFF_MISSING, "料金表の設定が不足しています", str(exc)
            )
            print(
                f"layer_model.py: {d_str}（請求月{billing_month}）を日次系列からスキップします: "
                f"{skip_reason['reason_label']}（{skip_reason['reason_detail']}）",
                file=sys.stderr,
            )
            continue

        l0_totals, l1_totals = l0_l1_by_date[d_str]
        l2_buy_sell = l2_by_date.get(d_str)
        l1s_buy_sell = l1s_by_date.get(d_str)

        daily_row = daily_by_date.get(d_str) or {}
        l3_buy_kwh = daily_row.get("buy_kwh")
        l3_sell_kwh = daily_row.get("sell_kwh")
        l3_available = l3_buy_kwh is not None and l3_sell_kwh is not None

        days.append({
            "date": d_str,
            "billing_month": billing_month,
            "layers": {
                "L0": daily_layer_dict(True, l0_totals.buy_kwh, l0_totals.sell_kwh, buy_price, sell_fit, sell_post_fit),
                "L1": daily_layer_dict(True, l1_totals.buy_kwh, l1_totals.sell_kwh, buy_price, sell_fit, sell_post_fit),
                "L1S": daily_layer_dict(
                    l1s_buy_sell is not None,
                    l1s_buy_sell[0] if l1s_buy_sell else None,
                    l1s_buy_sell[1] if l1s_buy_sell else None,
                    buy_price, sell_fit, sell_post_fit,
                ),
                "L2": daily_layer_dict(
                    l2_buy_sell is not None,
                    l2_buy_sell[0] if l2_buy_sell else None,
                    l2_buy_sell[1] if l2_buy_sell else None,
                    buy_price, sell_fit, sell_post_fit,
                ),
                "L3": daily_layer_dict(
                    l3_available, l3_buy_kwh, l3_sell_kwh, buy_price, sell_fit, sell_post_fit,
                    extra={"source": "sensor"} if l3_available else None,
                ),
            },
            "tariff_basis": "per_kwh_only",
            "tariff_provisional": provisional,
            "tariff_source_month": source_month,
            "interpolated_buckets": interpolated_values_by_date.get(d_str, 0),
            "interpolated_slots": interpolated_slots_by_date.get(d_str, 0),
        })
    return days


def build_in_progress(
    tariff: dict,
    daily_by_date: dict,
    profile_by_date: dict[str, list[Bucket]],
    today: date,
    *,
    ecoflow_soc_by_date: dict[str, float] | None = None,
) -> dict | None:
    """現在進行中の請求期間（todayを含む期間）の月途中集計（オーナー承認機能・2026-09-06、
    非連続usable日集合への変更はオーナー決定2026-09-20）。確定月（build_month_layers）と
    異なり、期間の全日が揃うのを待たず開始日〜period_end_actualまでのデータで compute_bill
    する（段階制・容量拠出金込み、通常どおり）。単価が未確定なら直近確定月の単価を暫定適用し
    tariff_provisional / tariff_source_month で明示する（確定表示にのみ捏造禁止方針を適用し、
    月途中集計は明示ラベル付きで暫定単価を許容 — オーナー承認済み）。

    2026-09-20オーナー決定（S_1深放電インシデント対策・Pi Wi-Fi断でin_progressが恒久停止した
    実害への対応）: 従来は「startから連続してusableな日」で打ち切っていたため、窓の途中に
    1日でも欠測が挟まると、それ以降にusableな日があっても一切反映されなかった（9/5・9/6の
    DELTAテレメトリ欠落、9/12〜9/14のWi-Fi断で2026-10請求月が永久に進まなくなった）。
    修正後は period_end_actual = min(end, today−1日)（today自体は部分行のため常に除外、
    QA再レビュー #2 を維持）に固定し、[start, period_end_actual] の範囲でusableな日
    （プロファイルがusable かつ daily.json に buy_kwh がある日、連続でなくてよい）だけを
    集めて4層すべてを同じ日集合で合算する（既存の「4層は必ず同一日集合」不変条件を維持）。
    days_covered はusable日数、days_elapsed は start〜period_end_actual の暦日数
    （usable日数とは独立。両者の差が「今回除外された日数」）、excluded_dates は
    [start, period_end_actual] のうちusableでない日と理由コード。
    L2のSOCはusable日を時系列順に連結して_simulate_l2_series_detailedでシミュレートし、
    非連続な箇所（欠測日をまたぐ箇所）では実測nichicon_socに再アンカーする（DDR §2.4を
    ギャップ発生のたびに適用。build_month_layersの90%スケール運用と同じ扱い）。
    [start, period_end_actual] にusableな日が1日も無ければ None を返す。
    """
    meter_read_day = tariff["meter_read_day"]
    billing_month = bill_model.billing_month_for_date(today, meter_read_day)
    start, end = bill_model.billing_period(billing_month, meter_read_day)
    period_days = (end - start).days + 1

    # QA再レビュー #2: 当日(today)は部分日なので常に除外する。
    period_end_actual = min(end, today - timedelta(days=1))
    if period_end_actual < start:
        return None  # 請求期間が始まったばかりで、まだ完了した日が1日も無い

    sell_fit = tariff["sell_price_yen_per_kwh"]["fit"]
    sell_post_fit = tariff["sell_price_yen_per_kwh"]["post_fit_assumed_for_readers"]
    effective_tariff, provisional, source_month = bill_model.resolve_effective_tariff(tariff, billing_month)

    # [start, period_end_actual] の範囲で、profileがusableな日を先に全て解決しておく。
    resolved_by_date: dict[str, list[Bucket]] = {}
    interpolated_values_by_date: dict[str, int] = {}
    interpolated_slots_by_date: dict[str, int] = {}
    for d in bill_model._daterange(start, period_end_actual):
        d_str = d.isoformat()
        day_buckets = profile_by_date.get(d_str)
        resolution = resolve_day_buckets(day_buckets, d)
        if resolution.buckets is not None:
            resolved_by_date[d_str] = resolution.buckets
            interpolated_values_by_date[d_str] = resolution.interpolated_values
            interpolated_slots_by_date[d_str] = resolution.interpolated_slots

    # usable_dates = プロファイルがusable かつ daily.json にbuy_kwhがある日の共通集合
    # （4層は必ず同一日集合、という既存不変条件をここで確定する）。連続でなくてよい。
    usable_dates: list[str] = []
    excluded_dates: list[dict] = []
    for d in bill_model._daterange(start, period_end_actual):
        d_str = d.isoformat()
        profile_ok = d_str in resolved_by_date
        daily_ok = (daily_by_date.get(d_str) or {}).get("buy_kwh") is not None
        if profile_ok and daily_ok:
            usable_dates.append(d_str)
        elif not profile_ok:
            excluded_dates.append(_day_exclusion_entry(d_str, profile_by_date.get(d_str)))
        else:
            excluded_dates.append({
                "date": d_str,
                "reason_code": bill_model.REASON_CODE_DAILY_MISSING,
                "reason_label": "計測データ欠測",
            })

    days_covered = len(usable_dates)
    days_elapsed = (period_end_actual - start).days + 1
    if days_covered == 0:
        return None

    # --- L3: センサー(daily.json)、usable_datesのみ合算（L0〜L2と同じ日集合） ---
    l3_buy_kwh = sum(daily_by_date[d]["buy_kwh"] for d in usable_dates)
    l3_sell_kwh = sum((daily_by_date[d].get("sell_kwh") or 0.0) for d in usable_dates)
    try:
        l3_bill = bill_model.compute_bill(effective_tariff, l3_buy_kwh, billing_month)
        l3_layer = available_layer(
            "measured", l3_buy_kwh, l3_sell_kwh, l3_bill.to_dict(),
            l3_bill.total_yen - _round_yen(l3_sell_kwh * sell_fit),
            l3_bill.total_yen - _round_yen(l3_sell_kwh * sell_post_fit),
            extra={"buy_source": "sensor", "sell_source": "sensor"},
        )
    except KeyError as exc:
        l3_layer = unavailable_layer(
            "measured", bill_model.reason(bill_model.REASON_CODE_TARIFF_MISSING, "料金表の設定が不足しています", str(exc))
        )

    # --- L0/L1/L2: usable_dates（L3と同じ日集合）のバケットを時系列順に連結して合算 ---
    period_interpolated_values = sum(interpolated_values_by_date[d] for d in usable_dates)
    period_interpolated_slots = sum(interpolated_slots_by_date[d] for d in usable_dates)
    ordered_buckets: list[Bucket] = []
    for d_str in usable_dates:
        ordered_buckets.extend(resolved_by_date[d_str])
    ordered_buckets.sort(key=lambda b: b.bucket_at)
    resampled = resample_buckets(ordered_buckets, BUCKET_MINUTES)
    l0_totals = simulate_l0(resampled)
    l1_totals = simulate_l1(resampled, pv_ac_efficiency=1.0)
    soc_start_pct = ordered_buckets[0].nichicon_soc if ordered_buckets[0].nichicon_soc is not None else 0.0
    l2_daily, soc_end_pct, l2_max_export = _simulate_l2_series_detailed(
        ordered_buckets, pv_ac_efficiency=1.0, initial_soc_pct=soc_start_pct
    )
    l2_totals = LayerTotals(
        buy_kwh=sum(v[0] for v in l2_daily.values()),
        sell_kwh=sum(v[1] for v in l2_daily.values()),
        max_export_w=l2_max_export,
    )
    boundary_storage_kwh = {
        "nichicon_soc_start_pct": round(soc_start_pct, 1), "nichicon_soc_end_pct": round(soc_end_pct, 1),
    }

    # L1S: L0〜L3と同じusable_dates（DDR §5.5「in_progressのL1SはL0〜L3と同じ日の集合」）。
    l1s_series, l1s_replay, l1s_gate_ok, l1s_unavail_reason = _compute_l1s_for_period(
        ordered_buckets, ecoflow_soc_by_date
    )
    l1s_totals = LayerTotals(
        buy_kwh=sum(v[0] for v in l1s_series.daily_kwh.values()),
        sell_kwh=sum(v[1] for v in l1s_series.daily_kwh.values()),
        max_export_w=l1s_series.max_export_w,
    )

    try:
        l0_layer = layer_dict(
            "estimated", True, l0_totals.buy_kwh, l0_totals.sell_kwh, effective_tariff, billing_month, sell_fit, sell_post_fit,
            extra={"excluded_dates": excluded_dates},
        )
        l1_layer = layer_dict(
            "estimated", True, l1_totals.buy_kwh, l1_totals.sell_kwh, effective_tariff, billing_month, sell_fit, sell_post_fit,
            extra={"excluded_dates": excluded_dates},
        )
        if l1s_gate_ok:
            l1s_layer = layer_dict(
                "estimated", True, l1s_totals.buy_kwh, l1s_totals.sell_kwh, effective_tariff, billing_month,
                sell_fit, sell_post_fit, extra={"excluded_dates": excluded_dates},
            )
        else:
            l1s_layer = unavailable_layer("estimated", l1s_unavail_reason)
        l2_layer = layer_dict(
            "estimated", True, l2_totals.buy_kwh, l2_totals.sell_kwh, effective_tariff, billing_month, sell_fit, sell_post_fit,
            extra={
                "soc_start_pct": round(soc_start_pct, 1), "soc_end_pct": round(soc_end_pct, 1),
                "excluded_dates": excluded_dates,
            },
        )
    except KeyError as exc:
        tariff_reason = bill_model.reason(bill_model.REASON_CODE_TARIFF_MISSING, "料金表の設定が不足しています", str(exc))
        l0_layer = unavailable_layer("estimated", tariff_reason)
        l1_layer = unavailable_layer("estimated", tariff_reason)
        l1s_layer = unavailable_layer("estimated", tariff_reason)
        l2_layer = unavailable_layer("estimated", tariff_reason)
        boundary_storage_kwh = None

    return {
        "billing_month": billing_month,
        "status": "in_progress",
        "usage_period": {"start": start.isoformat(), "end": end.isoformat(), "days": period_days},
        "days_covered": days_covered,
        "days_elapsed": days_elapsed,
        "period_end_actual": period_end_actual.isoformat(),
        "excluded_dates": excluded_dates,
        "layers": {"L0": l0_layer, "L1": l1_layer, "L1S": l1s_layer, "L2": l2_layer, "L3": l3_layer},
        "boundary_storage_kwh": boundary_storage_kwh,
        "l1s_replay": l1s_replay,
        "tariff_provisional": provisional,
        "tariff_source_month": source_month,
        "interpolated_buckets": period_interpolated_values,
        "interpolated_slots": period_interpolated_slots,
    }


def _is_confirmed_final_record(record: dict) -> bool:
    """QA指摘2026-09-26 N1: build_month_layers()のレコードが「確定」とみなせる最小条件
    （monthly_report.is_closable()の条件1〜4相当）。5番目のFIRST_REPORT_BILLING_MONTH
    防波堤はmonthly_report.py側の公開方針であり、layer_model.pyが持つべき知識ではないため
    ここには含めない。monthly_report.pyはlayer_model.pyをimportするため、逆方向のimport
    （layer_model.py -> monthly_report.py）は循環importになり不可。そのためこの最小判定を
    ここに複製する（is_closableの条件1〜4と完全に同じロジックを保つこと）。"""
    layers = record.get("layers", {})
    for key in ("L0", "L1", "L2", "L3"):
        if not layers.get(key, {}).get("available"):
            return False
    l3 = layers["L3"]
    if l3.get("buy_source") != "billed":
        return False
    if l3.get("sell_source") != "official_meter":
        return False
    uncertainty = record.get("uncertainty") or {}
    l2_band = uncertainty.get("L2") or {}
    if "net_cost_fit_yen_min" not in l2_band or "net_cost_fit_yen_max" not in l2_band:
        return False
    return True


def build_layers(
    tariff: dict,
    daily_by_date: dict,
    official_sell_by_month: dict,
    official_buy_by_month: dict,
    profile_by_date: dict[str, list[Bucket]],
    today: date | None = None,
    profile_source: str = DEFAULT_PROFILE_SOURCE_LABEL,
    publish_since: str | None = None,
    ecoflow_soc_by_date: dict[str, float] | None = None,
) -> dict:
    """publish_since: 'YYYY-MM-DD'。指定した場合、請求期間の開始日がこれより前の請求月は
    months/excluded_months/in_progress から除外し、daily は date>=publish_since の行のみに
    絞る（オーナー決定2026-09-23: 全チャネルが揃う前の断片的な過去データを公開しない。
    値そのものは変えず、公開する範囲だけを狭める「出力フィルタ」であり、L2のSOC連続性等の
    内部計算は従来どおりフィルタ前の全履歴を使う）。省略時（None）は自動算出した
    params.profile_since を使う（layer_model.py は本関数内で5分プロファイルの完全性から
    profile_since を求められる唯一のスクリプトのため、これが既定の「公開開始日」になる）。"""
    candidate_months: set[str] = set()
    if daily_by_date:
        dates = sorted(date.fromisoformat(d) for d in daily_by_date)
        candidate_months.update(bill_model.list_candidate_billing_months(dates[0], dates[-1]))
    if profile_by_date:
        pdates = sorted(date.fromisoformat(d) for d in profile_by_date)
        candidate_months.update(bill_model.list_candidate_billing_months(pdates[0], pdates[-1]))

    meter_read_day = tariff["meter_read_day"]

    # QA再レビュー(3回目) #2: params.profile_since は入力プロファイルの「最古行」（NULL列を
    # 含みうる、まだデータ整備中の日を含む）ではなく、全チャネルがusable判定された最初の日に
    # する（読者向け「今そろっているデータ（○○〜）」表記が実態と乖離しないよう）。
    # 最古行そのものは参考情報として profile_rows_since に別出しする。
    profile_rows_since = min(profile_by_date) if profile_by_date else None
    profile_since = None
    for d_str in sorted(profile_by_date):
        resolution = resolve_day_buckets(profile_by_date[d_str], date.fromisoformat(d_str))
        if resolution.buckets is not None:
            profile_since = d_str
            break

    # オーナー決定2026-09-23: publish_since省略時は自動算出したprofile_sinceを「公開開始日」
    # として採用する（全チャネルが揃う前の断片的な過去データを公開しない）。
    effective_publish_since = publish_since if publish_since is not None else profile_since

    today_resolved = today or date.today()

    months = []
    excluded = []
    preliminary_months = []
    for billing_month in sorted(candidate_months):
        period_start, period_end = bill_model.billing_period(billing_month, meter_read_day)
        if effective_publish_since is not None and period_start.isoformat() < effective_publish_since:
            continue
        record = build_month_layers(
            tariff, billing_month, daily_by_date, official_sell_by_month, official_buy_by_month, profile_by_date,
            ecoflow_soc_by_date=ecoflow_soc_by_date,
        )
        layers = record["layers"]
        if any(layer.get("available") for layer in layers.values()):
            months.append(record)
        else:
            # QA #4: 全層が unavailable の月は層ごとの理由を残す（一律の文言にしない）。
            # 各理由は {reason_code, reason_label, reason_detail} 形式（読者向けQAレビュー対応）。
            excluded.append({
                "billing_month": billing_month,
                "layer_reasons": {key: layer.get("unavailable_reason") for key, layer in layers.items()},
            })

        # 追補(2026-09-26「速報＋改訂」方式、QA指摘2026-09-26で修正、QA再指摘N1/N2で再修正):
        # L0〜L2がavailable(usable日数が閾値以上)で請求期間が終了済みの月はpreliminary_months
        # 候補にする。ただし既に確定済み(_is_confirmed_final_record)の月は対象外にする
        # （確定した月はmonths[]にだけ入れる。is_closableの完全な判定はFIRST_REPORT_
        # BILLING_MONTHの防波堤を含めmonthly_report.py側の責務だが、循環importを避けるため
        # 「計算上確定しているか」の最小判定はここに複製する）。L3だけがavailableな月
        # (L0〜L2がunavailable)はpreliminaryにしない。境界はperiod_end+PRELIMINARY_DELAY_DAYS
        # <= today_resolved（=today_resolvedがperiod_end+2日以降）。
        if not _is_confirmed_final_record(record) and period_end + timedelta(days=PRELIMINARY_DELAY_DAYS) <= today_resolved:
            preliminary_record = build_month_layers(
                tariff, billing_month, daily_by_date, official_sell_by_month, official_buy_by_month,
                profile_by_date, ecoflow_soc_by_date=ecoflow_soc_by_date, allow_provisional_tariff=True,
            )
            prelim_layers = preliminary_record["layers"]
            if all(prelim_layers[key].get("available") for key in ("L0", "L1", "L2")):
                preliminary_months.append(preliminary_record)

    cumulative = _build_cumulative(months)

    daily_layers = build_daily_layers(
        tariff, daily_by_date, profile_by_date, ecoflow_soc_by_date=ecoflow_soc_by_date
    )
    if effective_publish_since is not None:
        daily_layers = [d for d in daily_layers if d["date"] >= effective_publish_since]

    in_progress = build_in_progress(
        tariff, daily_by_date, profile_by_date, today_resolved, ecoflow_soc_by_date=ecoflow_soc_by_date
    )
    if (
        in_progress is not None
        and effective_publish_since is not None
        and in_progress["usage_period"]["start"] < effective_publish_since
    ):
        # 請求期間の開始が公開開始日より前の場合のみ隠す（実運用では publish_since は過去の
        # 固定値のため、進行中の請求期間がここに該当することは通常ない。将来の防御的措置）。
        in_progress = None

    return {
        "params": {
            "battery_charge_kwh_per_100soc": BATTERY_CHARGE_KWH_PER_100SOC,
            "battery_discharge_kwh_per_100soc": BATTERY_DISCHARGE_KWH_PER_100SOC,
            "battery_max_discharge_kw": BATTERY_MAX_DISCHARGE_KW,
            "pv_capacity_kw": PV_CAPACITY_KW,
            "pv_ac_efficiency": 1.00,
            "sell_price_yen_per_kwh_fit": tariff["sell_price_yen_per_kwh"]["fit"],
            "sell_price_yen_per_kwh_post_fit": tariff["sell_price_yen_per_kwh"]["post_fit_assumed_for_readers"],
            "profile_since": profile_since,
            "profile_rows_since": profile_rows_since,
            "profile_source": profile_source,
            "month_usable_fraction_threshold": MONTH_USABLE_FRACTION_THRESHOLD,
            "nichicon_charge_model": L2_NICHICON_CHARGE_MODEL,
            "nichicon_charge_model_note": L2_NICHICON_CHARGE_MODEL_NOTE,
            "_source": "ニチコンESS-H2L1製品仕様値を基に実測較正値で補正（蓄電池パラメータ出典）",
            "l1s_model": _l1s_model_params_dict(),
        },
        "months": months,
        "excluded_months": excluded,
        "cumulative": cumulative,
        "daily": daily_layers,
        "in_progress": in_progress,
        "preliminary_months": preliminary_months,
        "_note": _profile_source_note(profile_source),
    }


def _profile_source_note(profile_source: str) -> str:
    """params.profile_source に応じて_noteの文言を出し分ける（QA再レビュー(3回目) #1）。
    退避済みCSV(archive_csv_simple_avg、単純平均集計)由来のときだけ既知バイアス(+4.1%)の
    注記を出す。本番Pi側 energy_profile_5min（dt加重）に切り替わった後もバイアス注記を
    出し続けると読者に誤った印象を与えるため、出典を明記した文言に切り替える。"""
    if "archive_csv" in profile_source:
        return (
            "5分プロファイルは退避済みCSV（単純平均集計）を"
            "暫定的に使用しており、power_history由来チャンネル(solar_w/sell_w)に約+4.1%の既知バイアスが"
            "ある。Pi側 EnergyProfile5MinAggregator"
            "（dt加重、V1.00.059実装済み）の本番投入・データ蓄積後にこの入力を置き換え、再検証する。"
        )
    return (
        f"5分プロファイルは本番Pi側の実測集計（{profile_source}）を使用しています。"
        "退避済みCSV（単純平均集計）由来の既知バイアス（+4.1%）は本データには含まれません。"
    )


def _build_cumulative(months: list[dict]) -> dict:
    """「導入で年間いくら浮いているか」= 全4層が available な月の累計（オーナー決定）。
    L1/L2 も併記し「太陽光のみ」「＋蓄電池」の限界価値を可視化する（QA #9c）。

    オーナー決定2026-09-20: usable日が90〜100%の「scaled」月も available:true のため累計に
    含める（100%の「full」月と同列に合算する）。ただしscaled月が1つでも混じっている場合は
    includes_scaled_months:true を立て、L0〜L2が日数比換算の推定値である月を含むことを
    読者に開示する（L3は各月とも実測のまま、非対称性の開示）。"""
    full_months = [m for m in months if all(m["layers"][layer]["available"] for layer in ("L0", "L1", "L2", "L3"))]
    if not full_months:
        return {"months_included": 0, "available": False}
    total_l0 = sum(m["layers"]["L0"]["net_cost_fit_yen"] for m in full_months)
    total_l1 = sum(m["layers"]["L1"]["net_cost_fit_yen"] for m in full_months)
    total_l2 = sum(m["layers"]["L2"]["net_cost_fit_yen"] for m in full_months)
    total_l3 = sum(m["layers"]["L3"]["net_cost_fit_yen"] for m in full_months)
    includes_scaled_months = any(
        m["layers"][layer].get("estimation") == "scaled" for m in full_months for layer in ("L0", "L1", "L2")
    )
    net_cost_fit_yen = {"L0": total_l0, "L1": total_l1, "L2": total_l2, "L3": total_l3}
    # DDR §5.5: 採用する月の規則（L0〜L3がすべてavailable）は変えない。billing_monthsの
    # 全月でL1Sもavailableのときに限りL1Sキーを追加する（部分月の平均でごまかさない）。
    if full_months and all(m["layers"].get("L1S", {}).get("available") for m in full_months):
        net_cost_fit_yen["L1S"] = sum(m["layers"]["L1S"]["net_cost_fit_yen"] for m in full_months)
    return {
        "months_included": len(full_months),
        "available": True,
        "billing_months": [m["billing_month"] for m in full_months],
        "net_cost_fit_yen": net_cost_fit_yen,
        "saving_yen_fit": total_l0 - total_l3,
        "includes_scaled_months": includes_scaled_months,
    }


def _read_profile_rows(profile_path: Path | None) -> list[dict]:
    if profile_path is not None:
        text = profile_path.read_text(encoding="utf-8")
    else:
        if sys.stdin.isatty():
            return []
        text = sys.stdin.read()
    if not text.strip():
        return []
    return list(csv.DictReader(io.StringIO(text)))


def load_ecoflow_daily(path: Path | None) -> dict[str, float]:
    """DDR §4.3。ecoflow_daily.json（[{"date":..., "soc_start_pct":...}, ...]、容量加重の
    合計SOCのみ・S/N/台別値は含まない）を読み、date->soc_start_pctの辞書にする。
    省略時・空・JSON不正・配列でない・行の型が不正・soc_start_pctが数値でない/0〜100の範囲外の
    場合は例外を出さず、その行（またはファイル全体）を除外してstderrに警告を出す
    （QA指摘2026-09-24 F1: 既存4層を止めない。不正行だけ捨て、他の正常な行は活かす）。"""
    if path is None:
        return {}
    if not path.exists():
        print(f"layer_model.py: --ecoflow-daily {path} が見つかりません。L1Sはecoflow_soc_missingになります", file=sys.stderr)
        return {}
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return {}
    try:
        rows = json.loads(text)
    except json.JSONDecodeError as exc:
        print(f"layer_model.py: --ecoflow-daily {path} のJSONが不正です（{exc}）。空として扱います", file=sys.stderr)
        return {}
    if not isinstance(rows, list):
        print(
            f"layer_model.py: --ecoflow-daily {path} の内容が配列ではありません（{type(rows).__name__}）。空として扱います",
            file=sys.stderr,
        )
        return {}
    result: dict[str, float] = {}
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            print(f"layer_model.py: --ecoflow-daily {path} の{i}行目がobjectではありません（{row!r}）。この行を除外します", file=sys.stderr)
            continue
        d = row.get("date")
        pct = row.get("soc_start_pct")
        if not isinstance(d, str) or not d:
            print(f"layer_model.py: --ecoflow-daily {path} の{i}行目のdateが不正です（{d!r}）。この行を除外します", file=sys.stderr)
            continue
        if not isinstance(pct, (int, float)) or isinstance(pct, bool):
            print(f"layer_model.py: --ecoflow-daily {path} の{d}行のsoc_start_pctが数値ではありません（{pct!r}）。この行を除外します", file=sys.stderr)
            continue
        pct = float(pct)
        if not (0.0 <= pct <= 100.0):
            print(f"layer_model.py: --ecoflow-daily {path} の{d}行のsoc_start_pctが0〜100の範囲外です（{pct!r}）。この行を除外します", file=sys.stderr)
            continue
        result[d] = pct
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tariff", type=Path, default=DEFAULT_TARIFF_PATH, help="tariff.json のパス")
    parser.add_argument("--daily", type=Path, default=DEFAULT_DAILY_PATH, help="daily.json のパス")
    parser.add_argument("--official-sell", type=Path, default=DEFAULT_OFFICIAL_SELL_PATH, help="official_sell.json のパス")
    parser.add_argument("--official-buy", type=Path, default=DEFAULT_OFFICIAL_BUY_PATH, help="official_buy.json のパス")
    parser.add_argument(
        "--profile", type=Path, default=None,
        help="5分プロファイルCSVのパス（省略時はstdinから読む。本番運用ではPiからのSSH stdinパイプのみを使い、"
        "ファイルには書かない。--profileはローカル開発・テスト専用）",
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_PATH, help="出力先 layers.json のパス")
    parser.add_argument(
        "--daily-load-out", type=Path, default=DEFAULT_DAILY_LOAD_OUT_PATH,
        help="出力先 daily_load.json のパス（bill_model.py の bill_l0_no_solar 用）",
    )
    parser.add_argument(
        "--today", type=str, default=None,
        help="in_progress（月途中集計）の基準日('YYYY-MM-DD'、省略時は実行日）。テスト用。",
    )
    parser.add_argument(
        "--profile-source", type=str, default=DEFAULT_PROFILE_SOURCE_LABEL,
        help="params.profile_source に出力する説明文字列（Pi側 energy_profile_5min 投入後は明示的に変更する）",
    )
    parser.add_argument(
        "--publish-since", type=str, default=None,
        help="この日付('YYYY-MM-DD')より前が請求期間開始の請求月・この日付より前のdaily行を"
        "months/excluded_months/daily/in_progressから除外する（省略時は自動算出した"
        "params.profile_since を使う）",
    )
    parser.add_argument(
        "--ecoflow-daily", type=Path, default=None,
        help="ecoflow_daily.json（容量加重の合計SOCのみ・S/N/台別値なし）のパス。"
        "省略時はL1Sがすべてecoflow_soc_missingになる（DDR §4.3）",
    )
    args = parser.parse_args()

    tariff = json.loads(args.tariff.read_text(encoding="utf-8"))
    daily_by_date = bill_model.load_daily(args.daily) if args.daily.exists() else {}
    official_sell_by_month = bill_model.load_official_sell(args.official_sell)
    official_buy_by_month = bill_model.load_official_buy(args.official_buy)
    today = date.fromisoformat(args.today) if args.today else date.today()
    ecoflow_soc_by_date = load_ecoflow_daily(args.ecoflow_daily)

    rows = _read_profile_rows(args.profile)
    buckets = parse_profile_rows(rows)
    profile_by_date = group_by_date(buckets)

    if not profile_by_date:
        print("layer_model.py: 5分プロファイルが空のため L0/L1/L2 はすべて unavailable になります", file=sys.stderr)

    result = build_layers(
        tariff, daily_by_date, official_sell_by_month, official_buy_by_month, profile_by_date,
        today=today, profile_source=args.profile_source, publish_since=args.publish_since,
        ecoflow_soc_by_date=ecoflow_soc_by_date,
    )
    result["generated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        f"wrote: {args.out} ({len(result['months'])} months, {len(result['excluded_months'])} excluded, "
        f"{len(result['preliminary_months'])} preliminary, {len(result['daily'])} daily rows, "
        f"in_progress={'yes' if result['in_progress'] else 'no'})"
    )

    daily_load = {"days": build_daily_load(profile_by_date), "generated_at": result["generated_at"]}
    args.daily_load_out.parent.mkdir(parents=True, exist_ok=True)
    args.daily_load_out.write_text(json.dumps(daily_load, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote: {args.daily_load_out} ({len(daily_load['days'])} days)")


if __name__ == "__main__":
    main()
