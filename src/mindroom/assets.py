"""자산 목록: 제품(=세계관)·이미지·프롬프트 재료·폴백 영상.

- 제품·분면 라벨: assets/products.yaml
- 프롬프트 템플릿·세계관 묘사·오브젝트 풀: assets/prompts.yaml
- 이미지: <images_dir>/<product_id>/<quadrant>/*.jpg|png|webp  (world_id == product.id)
- 폴백 영상: <media.root>/<fallback_dir>/<world_id>/*.mp4
폴더는 호출할 때마다 다시 훑는다(임시 자산을 만든 직후에도 바로 보이게).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from luvfume.config import resolve_path

from .settings import media_path, mr

QUADRANTS: tuple[str, ...] = ("flutter", "comfort", "clarity", "calm")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")


@dataclass
class Product:
    id: str
    name: str
    name_ko: str
    world: str
    color: str
    tagline: str
    notes: dict
    keywords: list[str]
    card_lines: dict[str, str]
    placeholder: bool = False
    draft: bool = False


@dataclass
class ImageAsset:
    image_id: str      # images_dir 기준 상대 posix 경로
    path: Path
    world_id: str
    quadrant: str


@dataclass
class PromptAsset:
    id: str
    text: str          # 자리: {world_style} {slot1} {slot2}
    quadrants: list[str] = field(default_factory=list)


class AssetLibrary:
    def __init__(self, products: dict[str, Product], quadrant_labels: dict[str, dict], worlds: dict[str, dict],
                 templates: list[PromptAsset], images_dir: Path, fallback_root: Path | None):
        self.products = products
        self.quadrant_labels = quadrant_labels
        self._worlds = worlds
        self._templates = templates
        self.images_dir = images_dir
        self.fallback_root = fallback_root

    def images(self, world_id: str, quadrant: str) -> list[ImageAsset]:
        d = self.images_dir / world_id / quadrant
        if not d.is_dir():
            return []
        out = []
        for p in sorted(d.iterdir()):
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
                out.append(ImageAsset(p.relative_to(self.images_dir).as_posix(), p, world_id, quadrant))
        return out

    def all_images(self) -> list[ImageAsset]:
        return [img for w in self.products for q in QUADRANTS for img in self.images(w, q)]

    def prompts(self, quadrant: str) -> list[PromptAsset]:
        return [t for t in self._templates if quadrant in t.quadrants]

    def world_style(self, world_id: str) -> str:
        return str((self._worlds.get(world_id) or {}).get("style") or "")

    def objects(self, world_id: str, slot: int) -> list[str]:
        """slot 1 = 생물, 2 = 환경."""
        return [str(x) for x in (self._worlds.get(world_id) or {}).get(f"slot{slot}") or []]

    def fallback_videos(self, world_id: str | None) -> list[Path]:
        root = self.fallback_root
        if root is None or not root.is_dir():
            return []
        pattern = f"{world_id}/*.mp4" if world_id is not None else "*/*.mp4"
        return sorted(p for p in root.glob(pattern) if p.is_file())


def _read_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_library(cfg: dict) -> AssetLibrary:
    acfg = mr(cfg)["assets"]
    pdoc = _read_yaml(resolve_path(acfg["products"]))
    tdoc = _read_yaml(resolve_path(acfg["prompts"]))
    products: dict[str, Product] = {}
    for p in pdoc.get("products") or []:
        products[str(p["id"])] = Product(
            id=str(p["id"]), name=str(p.get("name") or ""), name_ko=str(p.get("name_ko") or ""),
            world=str(p.get("world") or ""), color=str(p.get("color") or "#888888"),
            tagline=str(p.get("tagline") or ""), notes=dict(p.get("notes") or {}),
            keywords=[str(k) for k in p.get("keywords") or []],
            card_lines={str(k): str(v) for k, v in (p.get("card_lines") or {}).items()},
            placeholder=bool(p.get("placeholder", False)), draft=bool(p.get("draft", False)),
        )
    templates = [PromptAsset(str(t["id"]), str(t["text"]), [str(q) for q in t.get("quadrants") or []])
                 for t in tdoc.get("templates") or []]
    return AssetLibrary(
        products=products,
        quadrant_labels=dict(pdoc.get("quadrant_labels") or {}),
        worlds=dict(tdoc.get("worlds") or {}),
        templates=templates,
        images_dir=resolve_path(acfg["images_dir"]),
        fallback_root=media_path(cfg, "fallback_dir"),
    )
