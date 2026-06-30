"""
config_guardian.py

Monitora os arquivos de configuração do EA FC26 (fcsetup.ini e
overrideAutodetect.lua) e restaura automaticamente uma versão de
referência ("baseline") sempre que o jogo sobrescrever os valores
configurados pelo usuário.

Contexto do problema:
    O FC26 tem uma rotina de "autodetect" que, em certos momentos
    (principalmente ao entrar no Ultimate Team), reescreve esses dois
    arquivos e reseta configurações gráficas, causando picos de uso de
    GPU e queda de FPS. Este script detecta a reescrita e restaura os
    valores corretos automaticamente.

Uso (menu interativo — duplo-clique ou sem argumentos):
    python config_guardian.py

Uso (linha de comando):
    1) Ajuste fcsetup.ini e overrideAutodetect.lua com os valores certos.
    2) python config_guardian.py snapshot
    3) python config_guardian.py watch   (deixe aberto enquanto joga)

Dependências: apenas biblioteca padrão do Python.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import logging.handlers
import shutil
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# Constantes de configuração
# ---------------------------------------------------------------------------

DEFAULT_FC26_DIR = Path.home() / "AppData" / "Local" / "EA SPORTS FC 26"
BASELINE_DIR = Path(__file__).resolve().parent / "baseline"
LOG_DIR = Path(__file__).resolve().parent / "logs"

# fcsetup.ini fica na raiz; overrideAutodetect.lua fica em settings/.
WATCHED_FILES = ("fcsetup.ini", "settings/overrideAutodetect.lua")

POLL_INTERVAL_SECONDS = 2.0
LOG_MAX_BYTES = 1 * 1024 * 1024   # 1 MB por arquivo de log
LOG_BACKUP_COUNT = 5               # mantém os 5 arquivos mais recentes


# ---------------------------------------------------------------------------
# Estruturas de dados
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class WatchedFile:
    """Representa um arquivo de configuração monitorado.

    Attributes:
        live_path: Caminho do arquivo real, usado pelo jogo.
        baseline_path: Caminho da cópia de referência ("boa").
    """

    live_path: Path
    baseline_path: Path


@dataclass
class SessionStats:
    """Acumula estatísticas de uma sessão de monitoramento.

    Attributes:
        started_at: Momento em que o monitoramento foi iniciado.
        restore_count: Número de restaurações por nome de arquivo.
    """

    started_at: datetime = field(default_factory=datetime.now)
    restore_count: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    def record_restore(self, filename: str) -> None:
        """Incrementa o contador de restaurações para um arquivo.

        Args:
            filename: Nome do arquivo restaurado (sem caminho completo).
        """
        self.restore_count[filename] += 1

    def total_restores(self) -> int:
        """Retorna o total de restaurações realizadas na sessão."""
        return sum(self.restore_count.values())

    def summary(self) -> str:
        """Gera um resumo legível da sessão.

        Returns:
            String com duração da sessão e contagem de restaurações.
        """
        ended_at = datetime.now()
        duration = ended_at - self.started_at
        total_seconds = int(duration.total_seconds())
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        duration_str = f"{hours:02d}h{minutes:02d}m{seconds:02d}s"

        lines = [
            f"Sessão encerrada. Duração: {duration_str}. "
            f"Total de restaurações: {self.total_restores()}."
        ]
        for filename, count in sorted(self.restore_count.items()):
            lines.append(f"  {filename}: {count} restauração(ões)")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def setup_logging(log_dir: Path) -> None:
    """Configura logging simultâneo no terminal e em arquivo com rotação.

    Cria um arquivo guardian.log na pasta log_dir. Quando o arquivo
    atinge LOG_MAX_BYTES, é renomeado automaticamente e um novo é criado,
    mantendo no máximo LOG_BACKUP_COUNT arquivos antigos.

    Args:
        log_dir: Diretório onde o arquivo de log será salvo.
    """
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "guardian.log"

    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Handler do terminal (mantém horário curto HH:MM:SS para leitura fácil)
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s [%(levelname)s] %(message)s",
            datefmt="%H:%M:%S",
        )
    )

    # Handler do arquivo com rotação automática
    file_handler = logging.handlers.RotatingFileHandler(
        log_file,
        maxBytes=LOG_MAX_BYTES,
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.addHandler(console_handler)
    root_logger.addHandler(file_handler)

    logging.info("Log iniciado. Arquivo: %s", log_file)


# ---------------------------------------------------------------------------
# Funções principais
# ---------------------------------------------------------------------------

def sha256_of(path: Path) -> str:
    """Calcula o hash SHA-256 do conteúdo de um arquivo.

    Args:
        path: Arquivo a ser hasheado.

    Returns:
        Digest hexadecimal. String vazia se o arquivo não existir.
    """
    if not path.exists():
        return ""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8192), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_watch_list(fc26_dir: Path, baseline_dir: Path) -> list[WatchedFile]:
    """Monta a lista de arquivos a serem monitorados.

    Args:
        fc26_dir: Diretório raiz dos arquivos de configuração do jogo.
        baseline_dir: Diretório onde as cópias de referência são salvas.

    Returns:
        Lista de WatchedFile, um para cada entrada em WATCHED_FILES.
    """
    return [
        WatchedFile(live_path=fc26_dir / name, baseline_path=baseline_dir / name)
        for name in WATCHED_FILES
    ]


def take_snapshot(watch_list: list[WatchedFile]) -> None:
    """Copia os arquivos atuais (reais) para a pasta de baseline.

    Rode isso uma vez, logo depois de ajustar manualmente os arquivos
    com os valores que você quer manter.

    Args:
        watch_list: Arquivos a serem salvos como referência.
    """
    for item in watch_list:
        if not item.live_path.exists():
            logging.warning("Arquivo não encontrado, pulando: %s", item.live_path)
            continue
        item.baseline_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item.live_path, item.baseline_path)
        logging.info("Baseline salva: %s", item.live_path.name)


def restore_from_baseline(item: WatchedFile, stats: SessionStats) -> None:
    """Sobrescreve o arquivo real com a cópia de baseline e registra a ação.

    Args:
        item: Par de arquivos (real + baseline) a ser restaurado.
        stats: Estatísticas da sessão atual, atualizado com a restauração.
    """
    shutil.copy2(item.baseline_path, item.live_path)
    stats.record_restore(item.live_path.name)
    total = stats.restore_count[item.live_path.name]
    logging.info(
        "Restaurado: %s (restaurações nesta sessão: %d)",
        item.live_path.name,
        total,
    )


def watch(watch_list: list[WatchedFile], interval_seconds: float) -> None:
    """Verifica periodicamente os arquivos e restaura em caso de alteração.

    Roda indefinidamente até ser interrompido com Ctrl+C. Ao encerrar,
    exibe e registra no log um resumo completo da sessão.

    Args:
        watch_list: Arquivos a serem monitorados.
        interval_seconds: Intervalo entre verificações, em segundos.

    Raises:
        FileNotFoundError: Se não houver baseline salva para algum arquivo.
    """
    for item in watch_list:
        if not item.baseline_path.exists():
            raise FileNotFoundError(
                f"Baseline ausente para '{item.live_path.name}'. "
                "Rode a opção 'Salvar configuração como referência' primeiro."
            )

    stats = SessionStats()
    logging.info(
        "Monitorando %d arquivo(s) a cada %.1fs. Pressione Ctrl+C para parar.",
        len(watch_list),
        interval_seconds,
    )

    known_good_hash = {
        item.live_path: sha256_of(item.baseline_path) for item in watch_list
    }

    try:
        while True:
            for item in watch_list:
                current_hash = sha256_of(item.live_path)
                if current_hash != known_good_hash[item.live_path]:
                    logging.warning(
                        "Alteração detectada em %s. Restaurando baseline...",
                        item.live_path.name,
                    )
                    restore_from_baseline(item, stats)
            time.sleep(interval_seconds)
    except KeyboardInterrupt:
        logging.info(stats.summary())


# ---------------------------------------------------------------------------
# Interface interativa (duplo-clique / sem argumentos)
# ---------------------------------------------------------------------------

def run_interactive_menu(log_dir: Path) -> int:
    """Executa um menu interativo simples, sem precisar de argumentos.

    Pensado para quem só vai dar duplo-clique no script ou no .exe.
    Usa sempre os caminhos padrão do Windows para o FC26.

    Args:
        log_dir: Diretório onde o arquivo de log será salvo.

    Returns:
        Código de saída do processo.
    """
    setup_logging(log_dir)
    watch_list = build_watch_list(DEFAULT_FC26_DIR, BASELINE_DIR)

    print("=== Config Guardian - EA FC26 ===")
    print(f"Pasta do jogo : {DEFAULT_FC26_DIR}")
    print(f"Log salvo em  : {log_dir / 'guardian.log'}")
    print()
    print("1) Salvar a configuração atual como referência")
    print("   (rode isso 1x, depois de ajustar fcsetup.ini e overrideAutodetect.lua)")
    print("2) Monitorar e restaurar automaticamente")
    print("   (deixe rodando minimizado enquanto joga)")
    print("3) Sair")
    print()

    choice = input("Escolha uma opção (1/2/3): ").strip()

    if choice == "1":
        take_snapshot(watch_list)
        input("\nPronto! Pressione Enter para sair.")
    elif choice == "2":
        try:
            watch(watch_list, POLL_INTERVAL_SECONDS)
        except FileNotFoundError as error:
            logging.error("%s", error)
            input("\nPressione Enter para sair.")
    else:
        print("Saindo.")

    return 0


# ---------------------------------------------------------------------------
# CLI (linha de comando)
# ---------------------------------------------------------------------------

def parse_args(argv: list[str]) -> argparse.Namespace:
    """Faz o parsing dos argumentos de linha de comando.

    Args:
        argv: Lista de argumentos, geralmente sys.argv[1:].

    Returns:
        Namespace com o subcomando escolhido e as opções.
    """
    parser = argparse.ArgumentParser(
        description=(
            "Protege os arquivos de configuração do EA FC26 "
            "contra sobrescrita automática."
        )
    )
    parser.add_argument(
        "--fc26-dir",
        type=Path,
        default=DEFAULT_FC26_DIR,
        help="Diretório raiz com fcsetup.ini do jogo.",
    )
    parser.add_argument(
        "--baseline-dir",
        type=Path,
        default=BASELINE_DIR,
        help="Diretório onde as cópias de referência são salvas.",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=LOG_DIR,
        help="Diretório onde o arquivo guardian.log será salvo.",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=POLL_INTERVAL_SECONDS,
        help="Intervalo entre verificações em segundos (modo watch).",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("snapshot", help="Salva os arquivos atuais como baseline.")
    subparsers.add_parser("watch", help="Monitora e restaura os arquivos automaticamente.")

    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Ponto de entrada da CLI.

    Sem argumentos (duplo-clique), abre o menu interativo.
    Com argumentos, executa o subcomando correspondente.

    Args:
        argv: Override opcional de argumentos, usado principalmente em testes.

    Returns:
        Código de saída do processo.
    """
    args_in = argv if argv is not None else sys.argv[1:]

    if not args_in:
        return run_interactive_menu(LOG_DIR)

    args = parse_args(args_in)
    setup_logging(args.log_dir)
    watch_list = build_watch_list(args.fc26_dir, args.baseline_dir)

    if args.command == "snapshot":
        take_snapshot(watch_list)
    elif args.command == "watch":
        watch(watch_list, args.interval)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
