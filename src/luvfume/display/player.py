"""LED 송출용 전체화면(테두리 없는) 플레이어. pygame 기반, 메인 스레드에서 실행.

PC HDMI -> LED 송출카드(Novastar 등). 송출카드가 HDMI 화면의 (x, y) 부터 캔버스 크기만큼을
LED 에 매핑하므로, 창을 그 위치/크기로 띄운다 (config.display.window).

명령 (다른 스레드에서 player.send(...)):
  ("image", path)  : 이미지를 천천히 확대하며 표시 (영상 생성 대기 화면)
  ("video", path)  : 영상 재생 (끝나면 idle 로)
  ("idle", None)   : 대기 화면
  ("quit", None)
"""
from __future__ import annotations

import os
import queue
import time
from pathlib import Path

import imageio_ffmpeg
import numpy as np


class LedPlayer:
    def __init__(self, canvas: tuple[int, int], pos: tuple[int, int] = (0, 0), fps: int = 30,
                 zoom: float = 1.06, crossfade_s: float = 1.0, idle_video: str = "", windowed: bool = False):
        self.w, self.h = canvas
        self.pos, self.fps, self.zoom, self.xf = pos, fps, zoom, crossfade_s
        self.idle_video = idle_video
        self.windowed = windowed
        self.q: queue.Queue = queue.Queue()

    def send(self, cmd: str, arg=None) -> None:
        self.q.put((cmd, arg))

    # ------------------------------------------------------------------ frames
    def _video_frames(self, path: Path):
        from ..video.ffmpeg import ffmpeg_exe

        ffmpeg_exe()  # 로컬 ffmpeg 사본 사용 설정
        gen = imageio_ffmpeg.read_frames(str(path), pix_fmt="rgb24", output_params=["-s", f"{self.w}x{self.h}"])
        next(gen)
        for raw in gen:
            yield np.frombuffer(raw, np.uint8).reshape(self.h, self.w, 3)

    def _image_frames(self, path: Path):
        import pygame

        img = pygame.image.load(str(path)).convert()
        iw, ih = img.get_size()
        s = max(self.w / iw, self.h / ih)
        t0 = time.perf_counter()
        while True:
            k = s * (1 + (self.zoom - 1) * min(1.0, (time.perf_counter() - t0) / 60.0))
            sw, sh = int(iw * k), int(ih * k)
            surf = pygame.transform.smoothscale(img, (sw, sh))
            yield surf.subsurface(((sw - self.w) // 2, (sh - self.h) // 2, self.w, self.h))

    # ------------------------------------------------------------------ main loop
    def run(self) -> None:
        import pygame

        os.environ["SDL_VIDEO_WINDOW_POS"] = f"{self.pos[0]},{self.pos[1]}"
        pygame.init()
        flags = 0 if self.windowed else pygame.NOFRAME
        screen = pygame.display.set_mode((self.w, self.h), flags)
        pygame.display.set_caption("luvfume LED")
        pygame.mouse.set_visible(self.windowed)
        clock = pygame.time.Clock()
        source = None            # 현재 프레임 제너레이터
        prev = None              # crossfade 용 직전 화면
        xf_t0 = 0.0

        def idle():
            return self._video_frames(Path(self.idle_video)) if self.idle_video else None

        source = idle()
        running = True
        while running:
            for ev in pygame.event.get():
                if ev.type == pygame.QUIT or (ev.type == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE):
                    running = False
            try:
                cmd, arg = self.q.get_nowait()
                prev, xf_t0 = screen.copy(), time.perf_counter()
                if cmd == "image":
                    source = self._image_frames(Path(arg))
                elif cmd == "video":
                    source = self._video_frames(Path(arg))
                elif cmd == "idle":
                    source = idle()
                elif cmd == "quit":
                    running = False
            except queue.Empty:
                pass

            frame = None
            if source is not None:
                try:
                    frame = next(source)
                except StopIteration:
                    prev, xf_t0 = screen.copy(), time.perf_counter()
                    source = idle()
            if frame is None:
                screen.fill((0, 0, 0))
            elif isinstance(frame, np.ndarray):
                pygame.surfarray.blit_array(screen, frame.swapaxes(0, 1))
            else:
                screen.blit(frame, (0, 0))
            if prev is not None:
                a = 1 - (time.perf_counter() - xf_t0) / max(self.xf, 1e-3)
                if a > 0:
                    prev.set_alpha(int(255 * a))
                    screen.blit(prev, (0, 0))
                else:
                    prev = None
            pygame.display.flip()
            clock.tick(self.fps)
        pygame.quit()


def player_from_config(cfg: dict, windowed: bool = False) -> LedPlayer:
    from .spec import display_spec

    d = cfg["display"]
    spec = display_spec(cfg)
    return LedPlayer(spec.canvas_px, (d["window"]["x"], d["window"]["y"]), cfg["postprocess"]["fps"],
                     d["hold_kenburns_zoom"], d["crossfade_s"], d.get("idle_video", ""), windowed)
