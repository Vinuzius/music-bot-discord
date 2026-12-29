# Arquitetura

## Módulos

| Arquivo | Responsabilidade |
|---|---|
| `bot.py` | Lê o `.env`, registra os comandos e inicia o bot (`MusicBot`) |
| `music.py` | `Music`: comandos, botões, permissões e textos mostrados no Discord |
| `player.py` | `Player`: fila, histórico e reprodução de um servidor. `Track`: uma música |
| `youtube.py` | Validação de links, leitura de dados com `yt-dlp` e fluxo de áudio |

`music.py` usa `player.py`, que usa `youtube.py`. O caminho inverso não existe: o `Player` só avisa a interface pela função `on_start`, chamada quando uma música começa.

## Estado

Há um `Player` por servidor, com:

- `queue`: próximas músicas;
- `history`: músicas já tocadas (`HISTORY_LIMIT`);
- `current`: música atual;
- `lock`: impede que dois comandos conectem ou iniciem uma música ao mesmo tempo.

## Como uma música toca

1. `/play` lê o link com `youtube.extract`. Em playlists, só a lista é lida; os dados de cada vídeo vêm na vez dele.
2. `Player.play_next` relê os dados se não existirem ou tiverem mais de uma hora (`INFO_MAX_AGE_SECONDS`), pois os endereços de áudio expiram.
3. `youtube.open_stream` roda o `yt-dlp` em outro processo, que envia o áudio pela saída padrão. O FFmpeg não baixa direto porque o YouTube respondia 403.
4. `FFmpegOpusAudio` repassa o áudio Opus sem reconverter.
5. `youtube.prebuffer` junta 3 segundos antes de tocar, para o início não sair acelerado. Sem áudio em 30 segundos, a música é pulada.
6. Ao terminar, o `discord.py` chama a função `after`, em outra thread, que agenda o próximo `play_next`.

Avançar, voltar, `/goto` e `/replay` ajustam a fila e interrompem a música atual; o passo 6 faz o resto.

## Testes

`tests/test_music.py` aciona o bot por comandos e botões. São simulados o cliente de voz, `youtube.extract`, `youtube.open_stream` e `FFmpegOpusAudio`. Eles não verificam o áudio real nem o acesso ao YouTube.

## Convenções

- Nomes de classes, variáveis e métodos em inglês; textos para o usuário em português.
- Lógica relacionada fica junta: evite classes usadas em um só lugar.
