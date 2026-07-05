CONFIG GUARDIAN - EA FC26
==========================
Programa desenvolvido para corrigir a queda de FPS no EA FC26,
causada por uma rotina interna do jogo que reseta automaticamente
as configurações gráficas durante o gameplay.


O QUE ESTÁ ACONTECENDO?
------------------------
O FC26 possui uma rotina que reescreve os arquivos de configuração
do jogo em momentos específicos (ao abrir, ao entrar no Ultimate
Team, ao iniciar partidas), resetando as configurações gráficas
para valores mais pesados. Com placas de vídeo mais modestas,
isso causa queda de FPS para ~10fps.

O Config Guardian monitora esses arquivos e os restaura
automaticamente sempre que o jogo tentar alterá-los.


LIMITAÇÃO CONHECIDA
--------------------
Em alguns casos, o jogo pode apresentar queda de FPS durante
a tela de carregamento mesmo com o programa rodando. Isso ocorre
porque o jogo aplica certas configurações diretamente em memória,
sem passar pelos arquivos que monitoramos. Esse comportamento é
um bug do FC26 que depende de correção pela EA.

O programa resolve a causa principal e mais frequente do problema.


PRÉ-REQUISITO
--------------
Ter o Python instalado no computador:
  https://www.python.org/downloads/

Na tela de instalação, marque obrigatoriamente a opção:
  "Add Python to PATH"
  (está na parte de baixo da primeira tela do instalador)

Depois de instalar, reinicie o computador.


═══════════════════════════════════════════════════════
PASSO 1 — CONFIGURE OS GRÁFICOS DO JOGO
(faça isso apenas uma vez)
═══════════════════════════════════════════════════════

Abra o FC26, vá em Configurações → Vídeo e ajuste:

  Qualidade gráfica geral : Baixo
  VSync                   : Desligado
  Limite de FPS           : Desligado
  Resolução               : A resolução nativa do seu monitor
  Taxa de atualização     : A taxa máxima do seu monitor

Salve e FECHE O JOGO COMPLETAMENTE.


═══════════════════════════════════════════════════════
PASSO 2 — CONFIGURE O PAINEL DA NVIDIA
(faça isso apenas uma vez)
═══════════════════════════════════════════════════════

Abra o Painel de Controle da NVIDIA → Gerenciar configurações
3D → Configurações do programa → selecione o executável do FC26.

  Taxa de quadros máxima : LIGADO → 90 (ou o valor que preferir)
  Sincronização vertical  : DESLIGADO
  Modo de baixa latência  : DESLIGADO
  Gerenciamento de energia: Normal

Dentro do jogo: VSync OFF e limite de FPS OFF.


═══════════════════════════════════════════════════════
PASSO 3 — CONFIGURAÇÃO AUTOMÁTICA DO PROGRAMA
(faça isso apenas uma vez)
═══════════════════════════════════════════════════════

Com o jogo fechado, abra o Config Guardian
(duplo-clique em config_guardian.py).

  → Escolha a opção 1: "Configuração automática"

O programa detecta a resolução e taxa de atualização do seu
monitor automaticamente. Pressione Enter para confirmar o FPS
sugerido e aguarde a conclusão.


═══════════════════════════════════════════════════════
PASSO 4 — SALVE O SEU PERFIL LIMPO
(faça isso apenas uma vez)
═══════════════════════════════════════════════════════

Este passo gera uma cópia do seu perfil de configurações dentro
do jogo. O programa vai precisar dessa cópia para restaurar o
perfil correto antes de cada sessão de jogo.

  4a. Abra o Config Guardian → escolha a opção 2:
      "Salvar perfil limpo atual como referência"

  4b. O programa vai orientar você a abrir o jogo.
      Abra o FC26, passe pela tela inicial e vá até o menu
      principal. NÃO inicie nenhuma partida ainda.

  4c. Feche o jogo completamente.

  4d. Volte ao programa e pressione Enter para confirmar.

Configuração inicial concluída. A partir de agora, siga o
procedimento diário abaixo antes de jogar.


═══════════════════════════════════════════════════════
USO DIÁRIO — FAÇA ISSO TODA VEZ ANTES DE JOGAR
═══════════════════════════════════════════════════════

  1. Feche o jogo completamente (se estiver aberto).

  2. Abra o Config Guardian → escolha a opção 3:
     "Monitorar e restaurar automaticamente"

  3. Aguarde a mensagem:
     "Perfil limpo restaurado. Abra o jogo agora."

  4. Só então abra o FC26 normalmente.

  5. Deixe a janela do Config Guardian minimizada enquanto
     joga. Para encerrar, feche a janela ou pressione Ctrl+C.

ATENÇÃO: abrir o jogo antes da mensagem aparecer pode fazer
o programa não funcionar corretamente naquela sessão.


═══════════════════════════════════════════════════════
SE O PROBLEMA VOLTAR (após atualização do jogo)
═══════════════════════════════════════════════════════

  1. Abra o FC26 sem o programa rodando.
  2. Reconfigure os gráficos para Baixo (Passo 1 acima).
  3. Feche o jogo.
  4. Abra o Config Guardian → opção 1 (Configuração automática).
  5. Abra o Config Guardian → opção 2 (Salvar perfil limpo).
  6. Retome o uso diário normalmente.


═══════════════════════════════════════════════════════
DESCRIÇÃO DAS OPÇÕES DO MENU
═══════════════════════════════════════════════════════

  1) Configuração automática
     Detecta a resolução e taxa de atualização do monitor e
     aplica as configurações nos arquivos do jogo.
     Use na configuração inicial ou após atualização do jogo.

  2) Salvar perfil limpo atual como referência
     Captura o perfil de configurações atual do jogo e salva
     como referência pessoal para restauração futura.
     Use na configuração inicial ou após atualização do jogo.

  3) Monitorar e restaurar automaticamente
     Uso diário. Restaura o perfil limpo e monitora os arquivos
     enquanto você joga, revertendo qualquer alteração automática
     feita pelo jogo.

  4) Sair


═══════════════════════════════════════════════════════
ESTRUTURA DE ARQUIVOS
═══════════════════════════════════════════════════════

Após a configuração inicial, a pasta ficará assim:

  config_guardian.py
  LEIA-ME.txt
  baseline\
    fcsetup.ini
    settings\
      overrideAutodetect.lua
      settings_profile_baseline    <- seu perfil pessoal
  logs\
    guardian.log                   <- registro de todas as sessões
  captured\
    (cópias dos arquivos alterados pelo jogo — para diagnóstico)

Não mova nem exclua nenhum arquivo da pasta baseline\.
