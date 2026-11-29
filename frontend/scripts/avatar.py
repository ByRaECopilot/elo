"""Pipeline del avatar de Elo: imagen con fondo blanco -> WebP con fondo transparente, en las variantes que usa la app.

Uso (desde app/frontend, con Pillow, numpy y scipy):
    python scripts/avatar.py                         # usa src/assets/elo-avatar-original.jpg y elo-avatar-animado.gif
    python scripts/avatar.py --still otra.png --anim otra.gif --out src/assets/elo

Para cambiar el avatar basta reemplazar esas dos imagenes (o pasar otras) y volver a correr el script: el codigo de la
app solo importa los archivos de salida y no cambia.

Salida (--out, por defecto src/assets/elo):
    elo-base.webp, elo-base@2x.webp       figura quieta recortada al personaje (alto 480 y 960); la usa el chip del modo compacto
    elo-anim.webp                         animacion en bucle, mismo encuadre en todos los cuadros
    elo-anim-poster.webp                  primer cuadro de la animacion: lo que ve quien pide menos movimiento

El fondo se quita por inundacion desde los bordes (el blanco encerrado dentro del personaje, como el de los ojos, se
conserva) y el borde se suaviza con un desvanecido leve; el halo blanco se descuenta del color de los pixeles del borde.
Si falta la animacion, solo se genera la figura quieta.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from PIL import Image, ImageSequence
from scipy import ndimage

ROOT = Path(__file__).resolve().parent.parent
WHITE_MIN = 236          # un pixel es "fondo" si sus tres canales llegan a este valor (el JPG trae ruido de compresion)
FEATHER = 0.8            # desvanecido del borde, en pixeles
STILL_HEIGHTS = {"elo-base.webp": 480, "elo-base@2x.webp": 960}
QUALITY = 82


def keep_main_pieces(figure: np.ndarray) -> np.ndarray:
    """Descarta motas sueltas (ruido del fondo): se queda con las piezas grandes del personaje (maletin, mano...)."""
    labels, count = ndimage.label(figure)
    if count == 0:
        return figure
    sizes = ndimage.sum(figure, labels, range(1, count + 1))
    keep = [i + 1 for i, size in enumerate(sizes) if size >= 0.05 * sizes.max()]
    return np.isin(labels, keep)


def cut_out(img: Image.Image) -> Image.Image:
    """Devuelve la imagen RGBA sin el blanco conectado a los bordes."""
    rgb = np.asarray(img.convert("RGB"), dtype=np.float32)
    white = rgb.min(axis=2) >= WHITE_MIN
    labels, _ = ndimage.label(white)
    border = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    background = np.isin(labels, border[border > 0])
    figure = keep_main_pieces(~background)
    alpha = ndimage.gaussian_filter(figure.astype(np.float32), FEATHER)
    alpha[~ndimage.binary_dilation(figure, iterations=2)] = 0.0         # el desvanecido no sangra hacia el fondo
    # el borde mezcla el personaje con el blanco: c = a*F + (1-a)*255  ->  F = (c - 255*(1-a)) / a
    a = np.clip(alpha, 1e-3, 1.0)[..., None]
    color = np.where(alpha[..., None] < 0.999, (rgb - 255.0 * (1.0 - a)) / a, rgb)
    out = np.dstack([np.clip(color, 0, 255), alpha * 255.0]).astype(np.uint8)
    return Image.fromarray(out, "RGBA")


def bbox_of(frames: list[Image.Image]) -> tuple[int, int, int, int]:
    """Caja que contiene al personaje en TODOS los cuadros: el encuadre no cambia durante la animacion."""
    boxes = [f.getchannel("A").point(lambda v: 255 if v > 8 else 0).getbbox() for f in frames]
    boxes = [b for b in boxes if b]
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def resized(img: Image.Image, height: int) -> Image.Image:
    return img.resize((round(img.width * height / img.height), height), Image.LANCZOS)


def save_webp(img: Image.Image, path: Path) -> None:
    img.save(path, "WEBP", quality=QUALITY, alpha_quality=95, method=6)
    print(f"{path.name}: {img.width}x{img.height}, {path.stat().st_size / 1024:.0f} kB")


def build_still(src: Path, out: Path) -> None:
    frame = cut_out(Image.open(src))
    frame = frame.crop(bbox_of([frame]))
    for name, height in STILL_HEIGHTS.items():
        save_webp(resized(frame, height), out / name)


def build_anim(src: Path, out: Path) -> None:
    gif = Image.open(src)
    durations = [f.info.get("duration", 100) for f in ImageSequence.Iterator(gif)]
    frames = [cut_out(f.convert("RGB")) for f in ImageSequence.Iterator(gif)]
    box = bbox_of(frames)
    frames = [f.crop(box) for f in frames]
    path = out / "elo-anim.webp"
    frames[0].save(path, "WEBP", save_all=True, append_images=frames[1:], duration=durations, loop=0,
                   quality=QUALITY - 8, alpha_quality=90, method=6, minimize_size=True)
    print(f"{path.name}: {frames[0].width}x{frames[0].height}, {len(frames)} cuadros, {path.stat().st_size / 1024:.0f} kB")
    save_webp(frames[0], out / "elo-anim-poster.webp")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--still", type=Path, default=ROOT / "src/assets/elo-avatar-original.jpg")
    ap.add_argument("--anim", type=Path, default=ROOT / "src/assets/elo-avatar-animado.gif")
    ap.add_argument("--out", type=Path, default=ROOT / "src/assets/elo")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    build_still(args.still, args.out)
    if args.anim.exists():
        build_anim(args.anim, args.out)


if __name__ == "__main__":
    main()
