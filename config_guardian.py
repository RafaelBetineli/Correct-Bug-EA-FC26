"""
config_guardian.py

Monitora os arquivos de configuracao do EA FC26 e restaura
automaticamente uma versao de referencia sempre que o jogo sobrescrever
os valores configurados pelo usuario, prevenindo a queda de FPS causada
pela rotina de autodetect do jogo.

Causa raiz identificada (por testes e diagnostico com logs reais):
    1. Ao abrir, o FC26 reescreve fcsetup.ini e overrideAutodetect.lua
       com configuracoes graficas pesadas (OverallGraphicsQuality=1,
       WindowedBorderless=1), causando picos de GPU e queda de FPS.
    2. Ao iniciar uma partida, o jogo carrega um arquivo binario Settings*
       da pasta settings/ com configuracoes de alta qualidade aplicadas
       em memoria durante o loading.

    Solucao confirmada em testes:
    - Antes de abrir o jogo, restaurar o arquivo Settings* limpo
      (capturado logo apos a criacao de um perfil novo).
    - Durante o jogo, restaurar fcsetup.ini e overrideAutodetect.lua
      sempre que o jogo tentar sobrescreve-los.

Uso (menu interativo):
    python config_guardian.py

Uso (linha de comando):
    python config_guardian.py autoconfig --fps 90
    python config_guardian.py watch

Dependencias: apenas biblioteca padrao do Python.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import logging
import logging.handlers
import re
import shutil
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------

DEFAULT_FC26_DIR = Path.home() / "AppData" / "Local" / "EA SPORTS FC 26"
BASELINE_DIR = Path(__file__).resolve().parent / "baseline"
LOG_DIR = Path(__file__).resolve().parent / "logs"
CAPTURE_DIR = Path(__file__).resolve().parent / "captured"

# Nome fixo com que o baseline do Settings* e salvo na pasta baseline/.
# O arquivo real tem timestamp no nome — esse nome fixo e so interno.
SETTINGS_BASELINE_NAME = "Settings_baseline"

WATCHED_FILES = ("fcsetup.ini", "settings/overrideAutodetect.lua")
POLL_INTERVAL_SECONDS = 0.5
LOG_MAX_BYTES = 1 * 1024 * 1024
LOG_BACKUP_COUNT = 5
ENUM_CURRENT_SETTINGS = -1

FCSETUP_KEY_MAP = {
    "RESOLUTIONWIDTH": "width",
    "RESOLUTIONHEIGHT": "height",
    "REFRESH_RATE": "refresh_rate",
    "TARGET_FRAME_RATE": "target_fps",
    "MAX_FRAME_RATE": "max_fps",
}
LUA_KEY_MAP = {
    "ResolutionWidth": "width",
    "ResolutionHeight": "height",
    "FullscreenRefreshRate": "refresh_rate",
    "TargetFrameRate": "target_fps",
    "OverallGraphicsQuality": "graphics_quality",
    "WindowedBorderless": "windowed_borderless",
}

TEMPLATE_CONTENT: dict[str, str] = {
    "fcsetup.ini": (
        "AUDIO_MIX_MODE = 0\r\n"
        "CONFIG_APP_LOCALE = en-US\r\n"
        "FULLSCREEN = 1\r\n"
        "FULLSCREEN_OUTPUT_INDEX = 0\r\n"
        "MSAA_LEVEL = 0\r\n"
        "RENDERINGQUALITY = 1\r\n"
        "RESOLUTIONWIDTH = 2560\r\n"
        "RESOLUTIONHEIGHT = 1080\r\n"
        "REFRESH_RATE = 165\r\n"
        "VOICECHAT = 0\r\n"
        "WAITFORVSYNC = 0\r\n"
        "MAX_FRAME_RATE = 0\r\n"
        "TARGET_FRAME_RATE = 90\r\n"
        "RENDERING_SCALE = 0.75\r\n"
        "WINDOWED_BORDERLESS = 1\r\n"
        "STRAND_BASED_HAIR = 0\r\n"
        "USE_GOAL_NETS_3D = -1\r\n"
        "NIS_AT_FULL_FPS = 1\r\n"
        "CROWD_QUALITY = 0\r\n"
        "GRASS_QUALITY = 0\r\n"
        "DYNAMIC_RESOLUTION = 1\r\n"
        "GRAPHICS_PRESET = 0\r\n"
        "MOTION_BLUR = 0\r\n"
        "CLOTH_QUALITY = 0\r\n"
        "DYNAMIC_AO_QUALITY = 0\r\n"
        "RESOLUTION_FOR_DISPLAY_MODE_LIST = 0_125830200|1_125830200|2_125830200|\r\n"
    ),
    "settings/overrideAutodetect.lua": (
        "FullscreenEnabled = 1\r\n"
        "FullscreenScreen = 0\r\n"
        "ResolutionWidth = 2560\r\n"
        "ResolutionHeight = 1080\r\n"
        "OverallGraphicsQuality = 0\r\n"
        "VSyncEnabled = 0\r\n"
        "FullscreenRefreshRate = 165\r\n"
        "MaxFrameRate = 0\r\n"
        "TargetFrameRate = 90\r\n"
        "ResolutionScale = 0.750000\r\n"
        "PresentInterval = 0\r\n"
        "WindowedBorderless = 0\r\n"
        "StrandBasedHair = 0\r\n"
        "UseGoalNets3d = -1\r\n"
        "NisAtFullFps = 1\r\n"
        "CrowdQuality = 0\r\n"
        "GrassQuality = 0\r\n"
        "MotionBlur = 0\r\n"
        "ClothQuality = 0\r\n"
        "DynamicAOQuality = 0\r\n"
        "DynamicResolution =  1\r\n"
        "MinWindowWidth =  1280\r\n"
        "MinWindowHeight =  720\r\n"
    ),
}


# ---------------------------------------------------------------------------
# Estruturas de dados
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class WatchedFile:
    """Par de arquivos: o real (usado pelo jogo) e a copia de referencia."""
    live_path: Path
    baseline_path: Path
    key_map: dict[str, str]


@dataclass(frozen=True)
class DisplaySettings:
    """Resolucao e taxa de atualizacao atuais do monitor principal."""
    width: int
    height: int
    refresh_rate: int


@dataclass
class SessionStats:
    """Estatisticas de uma sessao de monitoramento."""
    started_at: datetime = field(default_factory=datetime.now)
    restore_count: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    def record_restore(self, filename: str) -> None:
        self.restore_count[filename] += 1

    def total_restores(self) -> int:
        return sum(self.restore_count.values())

    def summary(self) -> str:
        ended_at = datetime.now()
        duration = ended_at - self.started_at
        total_seconds = int(duration.total_seconds())
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        lines = [
            f"Sessao encerrada. Duracao: "
            f"{hours:02d}h{minutes:02d}m{seconds:02d}s. "
            f"Total de restauracoes: {self.total_restores()}."
        ]
        for filename, count in sorted(self.restore_count.items()):
            lines.append(f"  {filename}: {count} restauracao(oes)")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def setup_logging(log_dir: Path) -> None:
    """Configura logging simultaneo no terminal e em arquivo com rotacao."""
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "guardian.log"

    file_handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setFormatter(logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    ))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(console_handler)
    root.addHandler(file_handler)
    logging.info("Log iniciado. Arquivo: %s", log_file)


# ---------------------------------------------------------------------------
# Deteccao de monitor (Windows API via ctypes)
# ---------------------------------------------------------------------------

class _DEVMODE(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", ctypes.c_wchar * 32),
        ("dmSpecVersion", ctypes.c_uint16),
        ("dmDriverVersion", ctypes.c_uint16),
        ("dmSize", ctypes.c_uint16),
        ("dmDriverExtra", ctypes.c_uint16),
        ("dmFields", ctypes.c_uint32),
        ("dmOrientation", ctypes.c_int16),
        ("dmPaperSize", ctypes.c_int16),
        ("dmPaperLength", ctypes.c_int16),
        ("dmPaperWidth", ctypes.c_int16),
        ("dmScale", ctypes.c_int16),
        ("dmCopies", ctypes.c_int16),
        ("dmDefaultSource", ctypes.c_int16),
        ("dmPrintQuality", ctypes.c_int16),
        ("dmColor", ctypes.c_int16),
        ("dmDuplex", ctypes.c_int16),
        ("dmYResolution", ctypes.c_int16),
        ("dmTTOption", ctypes.c_int16),
        ("dmCollate", ctypes.c_int16),
        ("dmFormName", ctypes.c_wchar * 32),
        ("dmLogPixels", ctypes.c_uint16),
        ("dmBitsPerPel", ctypes.c_uint32),
        ("dmPelsWidth", ctypes.c_uint32),
        ("dmPelsHeight", ctypes.c_uint32),
        ("dmDisplayFlags", ctypes.c_uint32),
        ("dmDisplayFrequency", ctypes.c_uint32),
    ]


def detect_display_settings() -> DisplaySettings:
    """Detecta resolucao e taxa de atualizacao do monitor principal."""
    if sys.platform != "win32":
        raise RuntimeError("Deteccao automatica so e suportada no Windows.")
    devmode = _DEVMODE()
    devmode.dmSize = ctypes.sizeof(_DEVMODE)
    if not ctypes.windll.user32.EnumDisplaySettingsW(
        None, ENUM_CURRENT_SETTINGS, ctypes.byref(devmode)
    ):
        raise OSError("Nao foi possivel consultar as configuracoes do monitor.")
    return DisplaySettings(
        width=int(devmode.dmPelsWidth),
        height=int(devmode.dmPelsHeight),
        refresh_rate=int(devmode.dmDisplayFrequency),
    )


# ---------------------------------------------------------------------------
# Leitura e escrita de arquivos de configuracao (formato chave = valor)
# ---------------------------------------------------------------------------

def resolve_field_values(
    display: DisplaySettings, target_fps: int
) -> dict[str, str]:
    """Monta os valores a aplicar nos arquivos de configuracao."""
    return {
        "width": str(display.width),
        "height": str(display.height),
        "refresh_rate": str(display.refresh_rate),
        "target_fps": str(target_fps),
        "max_fps": "0",
        "graphics_quality": "0",
        "windowed_borderless": "0",
    }


def apply_values_to_file(
    path: Path, key_map: dict[str, str], values: dict[str, str]
) -> int:
    """Atualiza campos especificos preservando o resto do arquivo."""
    if not path.exists():
        raise FileNotFoundError(f"Arquivo nao encontrado: {path}")

    raw_text = path.open(encoding="utf-8", newline="").read()
    lines = raw_text.splitlines(keepends=True)
    changed = 0

    for file_key, field_name in key_map.items():
        if field_name not in values:
            continue
        new_value = values[field_name]
        pattern = re.compile(
            rf"^(\s*{re.escape(file_key)}\s*=\s*)(.*?)(\r\n|\r|\n)?$"
        )
        for index, line in enumerate(lines):
            match = pattern.match(line)
            if match:
                prefix, old_value, newline = match.groups()
                newline = newline or ""
                if old_value.strip() != new_value:
                    lines[index] = f"{prefix}{new_value}{newline}"
                    changed += 1
                break

    path.open("w", encoding="utf-8", newline="").write("".join(lines))
    return changed


# ---------------------------------------------------------------------------
# Configuracao automatica
# ---------------------------------------------------------------------------

def auto_configure(watch_list: list[WatchedFile], target_fps: int) -> DisplaySettings:
    """Detecta monitor, aplica configuracoes otimizadas e salva como baseline."""
    display = detect_display_settings()
    values = resolve_field_values(display, target_fps)

    logging.info(
        "Monitor detectado: %dx%d @ %dHz. FPS alvo: %d.",
        display.width, display.height, display.refresh_rate, target_fps,
    )

    for item in watch_list:
        relative_name = next(
            name for name in WATCHED_FILES
            if item.live_path.name == Path(name).name
        )
        if item.baseline_path.exists():
            logging.info("Usando baseline existente: %s.", item.live_path.name)
        else:
            item.baseline_path.parent.mkdir(parents=True, exist_ok=True)
            item.baseline_path.write_text(
                TEMPLATE_CONTENT[relative_name], encoding="utf-8"
            )
            logging.info(
                "Baseline criada a partir do template: %s.", item.live_path.name
            )

        changed = apply_values_to_file(item.baseline_path, item.key_map, values)
        logging.info(
            "Baseline atualizada: %s (%d campo(s) alterado(s)).",
            item.live_path.name, changed,
        )
        item.live_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item.baseline_path, item.live_path)

    return display


# ---------------------------------------------------------------------------
# Gerenciamento do perfil binario Settings*
# ---------------------------------------------------------------------------

def find_settings_binary(settings_dir: Path) -> Path | None:
    """Localiza o arquivo Settings* mais recente na pasta settings do jogo."""
    candidates = sorted(settings_dir.glob("Settings*"))
    return candidates[-1] if candidates else None


def save_settings_baseline(settings_dir: Path, baseline_dir: Path) -> bool:
    """Salva o arquivo Settings* atual como baseline para uso futuro.

    Deve ser chamado com o jogo fechado, logo apos criar um perfil limpo.
    O arquivo e salvo com nome fixo (Settings_baseline) na pasta baseline/.

    Args:
        settings_dir: Pasta settings/ dentro da pasta do FC26.
        baseline_dir: Pasta onde a baseline sera salva.

    Returns:
        True se o arquivo foi salvo com sucesso, False se nao existia.
    """
    live_path = find_settings_binary(settings_dir)
    if live_path is None:
        logging.warning(
            "Nenhum arquivo Settings* encontrado em %s.", settings_dir
        )
        return False

    dest = baseline_dir / "settings" / SETTINGS_BASELINE_NAME
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(live_path, dest)
    logging.info(
        "Perfil limpo salvo como baseline: %s -> %s",
        live_path.name, dest.name,
    )
    return True


def restore_settings_before_launch(
    settings_dir: Path, baseline_dir: Path
) -> bool:
    """Restaura o perfil limpo na pasta do jogo antes de o jogo ser aberto.

    Remove qualquer Settings* existente (que pode ter configuracoes
    pesadas acumuladas) e copia a baseline com o nome que o jogo espera.
    Deve ser chamado ANTES de abrir o jogo.

    Args:
        settings_dir: Pasta settings/ dentro da pasta do FC26.
        baseline_dir: Pasta onde a baseline esta salva.

    Returns:
        True se restaurou com sucesso, False se nao havia baseline.
    """
    baseline_path = baseline_dir / "settings" / SETTINGS_BASELINE_NAME
    if not baseline_path.exists():
        logging.warning(
            "Baseline do perfil nao encontrada. Execute a opcao "
            "'Salvar perfil limpo' antes de monitorar."
        )
        return False

    # Remove Settings* existentes para evitar conflito.
    for old in settings_dir.glob("Settings*"):
        try:
            old.unlink()
        except OSError as exc:
            logging.warning("Nao foi possivel remover %s: %s", old.name, exc)

    # Copia a baseline com timestamp no nome — formato que o jogo reconhece.
    # O nome "Settings_baseline" nao e reconhecido pelo jogo; usar o formato
    # "Settings" + timestamp garante que o jogo encontre e carregue o arquivo.
    timestamp = int(time.time() * 1000)
    dest = settings_dir / f"Settings{timestamp}"
    shutil.copy2(baseline_path, dest)
    logging.info(
        "Perfil limpo restaurado em: %s (%d bytes). Abra o jogo agora.",
        dest.name, dest.stat().st_size,
    )
    return True


# ---------------------------------------------------------------------------
# Monitoramento principal
# ---------------------------------------------------------------------------

def sha256_of(path: Path) -> str:
    """Calcula o hash SHA-256 do conteudo de um arquivo."""
    if not path.exists():
        return ""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8192), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_watch_list(fc26_dir: Path, baseline_dir: Path) -> list[WatchedFile]:
    """Monta a lista de arquivos de texto a serem monitorados."""
    key_maps = {
        "fcsetup.ini": FCSETUP_KEY_MAP,
        "settings/overrideAutodetect.lua": LUA_KEY_MAP,
    }
    return [
        WatchedFile(
            live_path=fc26_dir / name,
            baseline_path=baseline_dir / name,
            key_map=key_maps[name],
        )
        for name in WATCHED_FILES
    ]


def take_snapshot(watch_list: list[WatchedFile]) -> None:
    """Copia os arquivos atuais do jogo para a pasta de baseline."""
    for item in watch_list:
        if not item.live_path.exists():
            logging.warning("Arquivo nao encontrado: %s", item.live_path)
            continue
        item.baseline_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item.live_path, item.baseline_path)
        logging.info("Baseline salva: %s", item.live_path.name)


def capture_and_restore(
    item: WatchedFile, stats: SessionStats, capture_dir: Path
) -> None:
    """Salva copia do arquivo alterado pelo jogo e restaura a baseline."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    capture_name = (
        f"{item.live_path.stem}_{timestamp}_captured{item.live_path.suffix}"
    )
    capture_path = capture_dir / capture_name
    capture_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(item.live_path, capture_path)

    try:
        content = item.live_path.read_text(encoding="utf-8", errors="replace")
        logging.info(
            "Conteudo capturado de %s:\n%s", item.live_path.name, content,
        )
    except Exception as exc:
        logging.warning("Nao foi possivel ler o conteudo: %s", exc)

    shutil.copy2(item.baseline_path, item.live_path)
    stats.record_restore(item.live_path.name)
    logging.info(
        "Restaurado: %s (restauracoes: %d) | salvo em: %s",
        item.live_path.name,
        stats.restore_count[item.live_path.name],
        capture_path.name,
    )


def watch(
    watch_list: list[WatchedFile],
    fc26_dir: Path,
    baseline_dir: Path,
    interval_seconds: float,
    capture_dir: Path,
) -> None:
    """Restaura o perfil limpo e monitora os arquivos de configuracao.

    Fluxo:
        1. Restaura o arquivo Settings* limpo na pasta do jogo (ANTES
           de abrir o jogo). O jogo vai ler esse arquivo limpo ao iniciar,
           evitando o carregamento de configuracoes pesadas em memoria.
        2. Monitora fcsetup.ini e overrideAutodetect.lua e restaura
           a baseline sempre que o jogo tentar sobrescreve-los.

    O arquivo Settings* NAO e monitorado durante a sessao — apenas
    restaurado uma vez antes do jogo abrir. Interferir nele durante o
    jogo causou instabilidade em testes anteriores.

    Args:
        watch_list: Arquivos de texto a serem monitorados.
        fc26_dir: Diretorio raiz do FC26.
        baseline_dir: Pasta onde as baselines estao salvas.
        interval_seconds: Intervalo entre verificacoes, em segundos.
        capture_dir: Pasta onde copias dos arquivos alterados sao salvas.
    """
    for item in watch_list:
        if not item.baseline_path.exists():
            raise FileNotFoundError(
                f"Baseline ausente para '{item.live_path.name}'. "
                "Rode a opcao 'Configuracao automatica' primeiro."
            )

    settings_dir = fc26_dir / "settings"
    restored = restore_settings_before_launch(settings_dir, baseline_dir)
    if not restored:
        logging.warning(
            "Continuando sem restaurar o perfil binario. "
            "Execute a opcao 'Salvar perfil limpo' para habilitar essa protecao."
        )

    stats = SessionStats()
    known_good_hash = {
        item.live_path: sha256_of(item.baseline_path) for item in watch_list
    }

    logging.info(
        "Monitorando %d arquivo(s) a cada %.1fs. "
        "Abra o jogo agora. Pressione Ctrl+C para parar.",
        len(watch_list), interval_seconds,
    )

    try:
        while True:
            for item in watch_list:
                current_hash = sha256_of(item.live_path)
                if current_hash != known_good_hash[item.live_path]:
                    logging.warning(
                        "Alteracao detectada em %s. Capturando e restaurando...",
                        item.live_path.name,
                    )
                    capture_and_restore(item, stats, capture_dir)
            time.sleep(interval_seconds)
    except KeyboardInterrupt:
        logging.info(stats.summary())


# ---------------------------------------------------------------------------
# Interface interativa
# ---------------------------------------------------------------------------

def prompt_target_fps(default_refresh_rate: int) -> int:
    suggestion = min(default_refresh_rate, 90) if default_refresh_rate > 0 else 60
    raw = input(f"FPS alvo [Enter para usar {suggestion}]: ").strip()
    if not raw:
        return suggestion
    try:
        value = int(raw)
        return value if value > 0 else suggestion
    except ValueError:
        print(f"Valor invalido, usando {suggestion}.")
        return suggestion


def run_interactive_menu(log_dir: Path) -> int:
    """Menu interativo para uso sem linha de comando."""
    setup_logging(log_dir)
    watch_list = build_watch_list(DEFAULT_FC26_DIR, BASELINE_DIR)
    settings_dir = DEFAULT_FC26_DIR / "settings"

    print("=== Config Guardian - EA FC26 ===")
    print(f"Pasta do jogo : {DEFAULT_FC26_DIR}")
    print(f"Log           : {log_dir / 'guardian.log'}")
    print()
    print("1) Configuracao automatica")
    print("   (detecta monitor, aplica configuracoes ideais e salva referencia)")
    print("2) Salvar perfil limpo atual como referencia")
    print("   (rode com o jogo fechado, logo apos criar um perfil novo)")
    print("3) Monitorar e restaurar automaticamente")
    print("   (rode ANTES de abrir o jogo — deixe rodando enquanto joga)")
    print("4) Sair")
    print()

    choice = input("Escolha uma opcao (1/2/3/4): ").strip()

    if choice == "1":
        try:
            display = detect_display_settings()
        except (OSError, RuntimeError) as error:
            logging.error("%s", error)
            input("\nPressione Enter para sair.")
            return 1
        print(
            f"\nMonitor detectado: {display.width}x{display.height} "
            f"@ {display.refresh_rate}Hz"
        )
        target_fps = prompt_target_fps(display.refresh_rate)
        auto_configure(watch_list, target_fps)
        print(
            "\nPronto! Configuracoes de texto aplicadas e salvas."
        )
        print(
            "Se ainda nao salvou o perfil limpo (opcao 2), faca isso "
            "antes de usar o monitoramento."
        )
        print(
            f"Lembrete: no painel Nvidia, limite FPS para {target_fps} "
            "e desative V-Sync."
        )
        input("\nPressione Enter para sair.")

    elif choice == "2":
        print()
        print("PASSO 1: Abra o FC26 agora.")
        print("         Passe pela tela inicial e va ate o menu principal.")
        print("         NAO inicie nenhuma partida.")
        print("PASSO 2: Feche o jogo completamente.")
        print("PASSO 3: Volte aqui e pressione Enter para salvar o perfil.")
        input("\nPressione Enter quando o jogo estiver fechado: ")
        ok = save_settings_baseline(settings_dir, BASELINE_DIR)
        if ok:
            print("\nPerfil limpo salvo com sucesso!")
            print(
                "A partir de agora, use sempre a opcao 3 (Monitorar) "
                "antes de abrir o jogo."
            )
        else:
            print("\nNenhum arquivo de perfil encontrado na pasta do jogo.")
            print(
                "Certifique-se de que abriu e fechou o jogo antes de "
                "pressionar Enter, e tente novamente."
            )
        input("\nPressione Enter para sair.")

    elif choice == "3":
        print()
        print("O programa vai restaurar o perfil limpo e monitorar os arquivos.")
        print("Nao abra o jogo antes que a mensagem 'Abra o jogo agora' apareca.")
        print()
        try:
            watch(
                watch_list, DEFAULT_FC26_DIR, BASELINE_DIR,
                POLL_INTERVAL_SECONDS, CAPTURE_DIR,
            )
        except FileNotFoundError as error:
            logging.error("%s", error)
            input("\nPressione Enter para sair.")

    else:
        print("Saindo.")

    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Protege configuracoes do EA FC26 contra sobrescrita automatica."
    )
    parser.add_argument("--fc26-dir", type=Path, default=DEFAULT_FC26_DIR)
    parser.add_argument("--baseline-dir", type=Path, default=BASELINE_DIR)
    parser.add_argument("--log-dir", type=Path, default=LOG_DIR)
    parser.add_argument("--interval", type=float, default=POLL_INTERVAL_SECONDS)

    subparsers = parser.add_subparsers(dest="command", required=True)
    autoconfig_p = subparsers.add_parser("autoconfig")
    autoconfig_p.add_argument("--fps", type=int, default=None)
    subparsers.add_parser("snapshot")
    subparsers.add_parser("save-profile")
    subparsers.add_parser("watch")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args_in = argv if argv is not None else sys.argv[1:]
    if not args_in:
        return run_interactive_menu(LOG_DIR)

    args = parse_args(args_in)
    setup_logging(args.log_dir)
    watch_list = build_watch_list(args.fc26_dir, args.baseline_dir)

    if args.command == "autoconfig":
        display = detect_display_settings()
        target_fps = args.fps if args.fps else min(display.refresh_rate, 90)
        auto_configure(watch_list, target_fps)
    elif args.command == "snapshot":
        take_snapshot(watch_list)
    elif args.command == "save-profile":
        save_settings_baseline(args.fc26_dir / "settings", args.baseline_dir)
    elif args.command == "watch":
        watch(
            watch_list, args.fc26_dir, args.baseline_dir,
            args.interval, CAPTURE_DIR,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
