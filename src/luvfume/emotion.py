"""EEG 특징 -> (valence, arousal) -> 감정 라벨.

Russell 원형(circumplex) 모델. 라벨/각도는 이미지 카탈로그의 emotion 컬럼과 같은 어휘를 사용.
지금은 해석 가능한 규칙 기반이며, 현장 데이터가 쌓이면 research/ 에서 가중치를 재추정한다.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from .eeg.features import SniffFeatures, WindowFeatures

# 두 프로토콜의 특징 객체. 감정 계산에 필요한 필드(faa / beta_alpha / z)는 이름이 같다.
Features = SniffFeatures | WindowFeatures

# 각도(도) : 0 = +valence, 90 = +arousal
EMOTIONS: dict[str, float] = {
    "joy": 45,          # 설렘/기쁨     (V+, A+)
    "excited": 80,      # 활기/고양
    "tense": 120,       # 긴장/강렬함
    "melancholy": 210,  # 쓸쓸함/아련함 (V-, A-)
    "dreamy": 260,      # 몽환/나른함
    "calm": 300,        # 평온/안정
    "serene": 340,      # 포근/따뜻함   (V+, A-)
    "romantic": 15,     # 낭만/사랑
}
NEUTRAL = "neutral"

# mindroom 이미지 선택용 4분면 (id -> 한글 라벨). mindroom.assets.QUADRANTS 와 키가 같아야 한다.
QUADRANTS: dict[str, str] = {"flutter": "설렘", "comfort": "편안함", "clarity": "또렷함", "calm": "차분함"}


def classify_quadrant(v: float, a: float) -> str:
    """V>=0,A>=0 flutter / V>=0,A<0 comfort / V<0,A>=0 clarity / V<0,A<0 calm."""
    if v >= 0:
        return "flutter" if a >= 0 else "comfort"
    return "clarity" if a >= 0 else "calm"


@dataclass
class EmotionResult:
    valence: float
    arousal: float
    label: str
    intensity: float
    angle_deg: float

    def to_dict(self) -> dict:
        return asdict(self)


def to_valence_arousal(f: Features, cfg: dict) -> tuple[float, float]:
    ecfg = cfg["emotion"]
    z = f.z or {}
    if not z:  # 기준선 없으면 원값을 대략 스케일링 (fallback)
        z = {"faa": f.faa / 0.3, "p300": f.p300_amp_uv / 5.0, "beta_alpha": f.beta_alpha}
    # 보정: 시향 자체가 반응을 유발해 z 가 한쪽으로 치우침 -> 모집단 전형값을 빼고 스케일
    off, sc = ecfg.get("z_offsets", {}), ecfg.get("z_scales", {})
    z = {k: (v - off.get(k, 0.0)) / sc.get(k, 1.0) for k, v in z.items()}
    vw, aw = ecfg["valence_weights"], ecfg["arousal_weights"]
    v = sum(w * z.get(k, 0.0) for k, w in vw.items()) / max(sum(vw.values()), 1e-9)
    a = sum(w * z.get(k, 0.0) for k, w in aw.items()) / max(sum(aw.values()), 1e-9)
    s = ecfg["squash"]
    return math.tanh(v / s), math.tanh(a / s)


def classify(v: float, a: float, neutral_radius: float = 0.15) -> EmotionResult:
    r = math.hypot(v, a)
    ang = math.degrees(math.atan2(a, v)) % 360
    if r < neutral_radius:
        return EmotionResult(v, a, NEUTRAL, r, ang)

    def dist(x: float) -> float:
        d = abs(ang - x) % 360
        return min(d, 360 - d)

    label = min(EMOTIONS, key=lambda k: dist(EMOTIONS[k]))
    return EmotionResult(v, a, label, min(r, 1.0), ang)


def analyze(f: Features, cfg: dict) -> EmotionResult:
    v, a = to_valence_arousal(f, cfg)
    return classify(v, a, cfg["emotion"]["neutral_radius"])
