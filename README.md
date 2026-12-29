# music-bot-discord

Bot de música para servidor privado no Discord. Toca vídeos e playlists do YouTube, com fila, histórico e botões de controle.

- [Instalação](#instalação)
- [Como usar](#como-usar)
- [Comandos](#comandos)
- [Botões](#botões)
- [Rodando em mais de um computador](#rodando-em-mais-de-um-computador)
- [Atualização](#atualização)
- [Problemas comuns](#problemas-comuns)
- [Limitações](#limitações)
- [Desenvolvimento](#desenvolvimento)

## Instalação

### 1. O que você precisa

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) no Windows e no macOS, ou Docker Engine com o plugin Compose no Linux. Deixe-o aberto antes de rodar o bot.
- [Git](https://git-scm.com/downloads), para baixar e atualizar o projeto.

Python, FFmpeg e Deno (runtime JavaScript) **não** precisam ser instalados: eles vão dentro da imagem Docker.

### 2. Criar o bot no Discord

1. Acesse o [Discord Developer Portal](https://discord.com/developers/applications) e clique em **New Application**.
2. Abra **Bot**, clique em **Reset Token** e copie o token. Ele só aparece nesse momento.
3. Abra **General Information** e copie o **Application ID**.
4. Troque `SEU_APPLICATION_ID` no endereço abaixo, abra-o no navegador e escolha o servidor:

```
https://discord.com/oauth2/authorize?client_id=SEU_APPLICATION_ID&permissions=3148800&integration_type=0&scope=bot+applications.commands
```

O endereço pede apenas as permissões que o bot usa: ver canais, enviar mensagens, conectar e falar.

> **O token é a senha do bot.** Não o envie em conversas públicas nem para o GitHub. Se vazar, use **Reset Token**.

### 3. Baixar e configurar

```bash
git clone https://github.com/Vinuzius/music-bot-discord.git
cd music-bot-discord
cp .env.example .env
```

Preencha o arquivo `.env`, sem aspas:

| Variável | Obrigatória | O que é |
|---|---|---|
| `DISCORD_TOKEN` | Sim | Token copiado no passo anterior |
| `GUILD_ID` | Não | ID do servidor. Faz os comandos aparecerem na hora |

Para obter o `GUILD_ID`, ative **Configurações > Avançado > Modo desenvolvedor** no Discord, clique com o botão direito no ícone do servidor e escolha **Copiar ID do servidor**. Sem ele, os comandos valem para todos os servidores, mas podem demorar a aparecer.

### 4. Rodar

```bash
docker compose up --build -d
```

| Para | Comando |
|---|---|
| Ver os logs | `docker compose logs -f` |
| Desligar | `docker compose down` |
| Ligar de novo | `docker compose up -d` |

Enquanto não for desligado, o bot volta sozinho quando o Docker é iniciado.

## Como usar

1. Entre em uma chamada de voz.
2. Use `/play` com um ou mais links.
3. Controle a música pelos botões da mensagem **Tocando agora**.

Links aceitos:

| Link | Resultado |
|---|---|
| `youtube.com/watch?v=...` ou `youtu.be/...` | Um vídeo |
| `youtube.com/shorts/...` ou `youtube.com/live/...` | Um vídeo |
| `youtube.com/playlist?list=...` | A playlist inteira (precisa ser pública ou não listada) |
| `youtube.com/watch?v=...&list=...` | Somente o vídeo, não a playlist |

Links de `music.youtube.com` também são aceitos.

## Comandos

| Comando | O que faz | Precisa estar na chamada |
|---|---|---|
| `/play links` | Adiciona vídeos e playlists à fila. Separe vários links por espaço | Em alguma chamada |
| `/join` | Leva o bot para a sua chamada | Em alguma chamada |
| `/leave` | Sai da chamada e apaga a fila e o histórico | Não |
| `/queue [página]` | Mostra a música atual e as próximas, 10 por página | Não |
| `/goto posição` | Pula para a música desse número no `/queue` | Na do bot |
| `/remove posição` | Tira da fila a música desse número no `/queue` | Na do bot |
| `/clear` | Apaga as próximas músicas; a atual continua | Na do bot |
| `/history [página]` | Mostra o que já tocou, da mais recente para a mais antiga | Não |
| `/replay posição` | Volta para a música desse número no `/history` | Na do bot |
| `/help` | Explica os comandos e botões | Não |

**`/goto`:** a música atual e as puladas vão para o histórico.

**`/replay`:** toca a música escolhida e depois segue a mesma ordem de antes.

## Botões

| Botão | O que faz |
|---|---|
| ⏮️ Voltar | Toca a música anterior |
| ▶️ Tocar | Retoma a música pausada |
| ⏸️ Pausar | Pausa |
| ⏭️ Avançar | Passa para a próxima |
| 🔀 Embaralhar | Embaralha as próximas músicas |
| 📜 Fila | Mostra a fila só para você |
| 🗑️ Limpar | Apaga as próximas músicas, sem pedir confirmação |
| ❓ Ajuda | Mostra a ajuda só para você |
| 🕘 Histórico | Mostra o histórico só para você |
| 🔁 Replay | Pede um número do histórico e volta para essa música |

**Fila**, **Histórico** e **Ajuda** podem ser usados por qualquer pessoa. Os demais exigem estar na mesma chamada que o bot. Os botões ficam apenas na mensagem **Tocando agora** mais recente.

## Rodando em mais de um computador

Outra pessoa pode rodar o bot no computador dela seguindo a [instalação](#instalação).

| Opção | Como fica |
|---|---|
| Cada pessoa cria o próprio bot | Cada uma usa o seu token. Os bots são independentes |
| Todos usam o mesmo token | É o mesmo bot. **Só um computador pode rodá-lo por vez**, e quem tem o token controla o bot |

A fila e o histórico não passam de um computador para outro.

## Atualização

```bash
git pull
docker compose up --build -d
```

## Problemas comuns

| Problema | O que fazer |
|---|---|
| Os comandos não aparecem | Aperte `Ctrl+R` no Discord. Preencha `GUILD_ID` e reinicie o bot |
| `Defina DISCORD_TOKEN no arquivo .env` | Preencha o token no `.env` |
| `Cannot connect to the Docker daemon` | Abra o Docker Desktop |
| Músicas param de tocar ou dão erro | O YouTube pode ter mudado. Atualize a versão do `yt-dlp` em `requirements.txt` e rode com `--build` |
| Um vídeo não toca | Vídeos privados, removidos ou que exigem login não são suportados |
| O bot aparece tocando, mas sem som | Veja se ele não está silenciado. Mantenha `davey==0.1.7`: a versão 0.2 causa silêncio |
| Som de baixa qualidade | Aumente a taxa de bits do canal de voz |

Antes de compartilhar um log, apague os endereços `googlevideo.com`: eles contêm o seu IP.

## Limitações

- A fila e o histórico ficam na memória e se perdem quando o bot é desligado.
- O histórico guarda as últimas 1000 músicas.
- O bot não sai sozinho quando a chamada fica vazia. Use `/leave`.
- O Spotify ainda não é suportado.
- O áudio não é salvo no disco.
- Baixar áudio do YouTube por bots contraria os termos da plataforma. Use por sua conta, em servidor privado.

## Desenvolvimento

Rode os testes (com o `.env` já criado). Eles simulam o Discord e o YouTube:

```bash
docker compose run --rm --build tests
```

A organização do código está em [docs/arquitetura.md](docs/arquitetura.md), e o andamento das funcionalidades em [checklist.md](checklist.md).
