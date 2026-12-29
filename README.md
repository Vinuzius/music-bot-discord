# music-bot-discord

Bot de música para servidor privado no Discord.

## O que você precisa

Só o Docker (no Windows e no macOS, o Docker Desktop). FFmpeg e Deno (runtime JavaScript) são instalados dentro da imagem.

## Criar o bot no Discord

1. Acesse https://discord.com/developers/applications e crie uma aplicação.
2. Em **Bot**, gere o token e guarde-o.
3. Em **OAuth2 > URL Generator**, marque os escopos `bot` e `applications.commands` e as permissões **View Channels**, **Send Messages**, **Connect** e **Speak**.
4. Abra a URL gerada e adicione o bot ao seu servidor.

## Rodar

1. Copie `.env.example` para `.env` e preencha `DISCORD_TOKEN`.
2. Execute `docker compose up --build -d`.
3. Veja os logs com `docker compose logs -f`.
4. Para parar, use `docker compose down`.

## Comandos

- `/join`: entra na sua chamada de voz
- `/play <links>`: toca vídeos e playlists públicas do YouTube (vários links separados por espaço). Para adicionar a playlist inteira, use o link `youtube.com/playlist?list=...`; um link de vídeo dentro de uma playlist adiciona só o vídeo
- `/queue [página]`: mostra a música atual e as próximas
- `/goto <posição>`: pula direto para a música com esse número em `/queue`; as puladas vão para o histórico do botão Voltar
- `/history [página]`: mostra o que já tocou, da mais recente para a mais antiga
- `/replay <posição>`: volta para a música com esse número em `/history`; depois dela a ordem se repete
- `/help`: explica os comandos e botões
- `/clear`: limpa as próximas músicas; a atual continua tocando
- `/remove <posição>`: remove a música com esse número em `/queue`
- `/leave`: sai da chamada e limpa a fila

## Botões

A mensagem **Tocando agora** traz os botões voltar, tocar, pausar, avançar, embaralhar, fila, limpar, ajuda, histórico e replay. Os botões **Fila**, **Histórico** e **Ajuda** podem ser usados por qualquer pessoa, e só ela vê a resposta. Os demais exigem estar na mesma chamada que o bot.

## Testes

```bash
docker compose run --rm --build tests
```

Os testes simulam o Discord e o YouTube, então não precisam de token.

## Estrutura

- `bot.py`: inicialização
- `music.py`: comandos, botões e mensagens
- `player.py`: fila, histórico e reprodução de cada servidor
- `youtube.py`: links, dados dos vídeos e áudio
