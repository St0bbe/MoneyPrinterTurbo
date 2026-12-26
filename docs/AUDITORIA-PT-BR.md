# Auditoria técnica — MoneyPrinterTurbo (26/12/2026)

## Correções

- Fila: reserva de capacidade antes de criar o thread, despacho de tarefas pendentes sem furar a fila, validação de parâmetros e restauração do contador em falhas de inicialização.
- Redis: serialização dos modelos corretos de vídeo, áudio e legenda; paginação de estados sem tentar acessar a fila Redis como hash.
- Geração: exceções passam a encerrar tarefas com estado de falha; legendas sem resultado não são declaradas concluídas.
- Vídeo: duração e contagem validadas, erro explícito se não houver clipes, processamento de imagens separado por tarefa e duração final limitada à narração.
- Áudio: WAV, M4A, AAC, FLAC e OGG funcionam na leitura de duração além de MP3; criação do diretório de saída no Gemini TTS; voz padrão brasileira quando o idioma é pt-BR.
- Materiais: downloads temporários e atômicos, verificação do HTTP e mídia antes de cachear, seleção de resolução compatível no Pexels.
- Segurança: restrição de caminhos de áudio e fontes, validação de upload e limite configurável, autenticação opcional das rotas e arquivos da API, remoção de chaves de logs de busca e mascaramento na interface, proteção contra symlinks e exclusão de tarefas ainda ativas. A interface WebUI continua destinada ao uso local/privado, não a um servidor público sem autenticação.
- Streaming: respostas HTTP de vídeo e intervalos de bytes tratados pelo FileResponse.
- Configuração: escrita atômica de TOML, sem exclusão automática de diretórios; integração Upload-Post na seção correta com compatibilidade para configurações antigas; acesso à GPU no serviço WebUI do Docker Compose.
- Interface: seleção pt-BR e pt-PT, limpeza do handler de logs e nomes de uploads únicos; inicializador do Windows usa o diretório do projeto.

## Como testar no Windows

No PowerShell, na pasta deste repositório:

```powershell
uv sync --frozen
.\webui.bat
```

Abra **http://127.0.0.1:8501**. Se a porta estiver ocupada, use a porta indicada pelo terminal.

Para testar sem API paga de roteiro ou de busca de materiais:
1. Escolha Português Brasileiro e pt-BR ou detecção automática.
2. Informe um roteiro próprio no campo de roteiro.
3. Escolha materiais locais e envie uma imagem ou um vídeo próprio.
4. Envie uma narração local WAV ou MP3 ou configure uma voz.
5. Desative música de fundo e exporte o vídeo.

A narração online, pesquisa de mídia, IA de roteiro e publicação em redes sociais requerem acesso aos respectivos serviços. Nenhuma publicação foi feita durante a auditoria. Se utilizar `custom_audio_file` diretamente na API, coloque o arquivo em `storage/local_audio` ou em um diretório de tarefa. Para limitar o acesso à API, defina uma chave privada em `[app].api_key` e envie o cabeçalho `x-api-key`. O limite padrão por upload na API é 500 MiB, configurável em `[app].max_upload_size_mb`.

## Validação

- Instalação das versões de requirements.txt concluída, `pip check` sem conflitos.
- Compilação sintática da API, serviços, interface e testes concluída.
- 107 testes executados: 103 aprovados, 4 testes externos ignorados por padrão.
- 1 teste de quebra de linha que depende da fonte STHeitiMedium.ttc não foi executado na cópia de auditoria (fonte de grande tamanho não transferida). O arquivo original do repositório permanece intacto.
- Teste de ponta a ponta: imagem sintética e WAV silencioso geraram MP4 de 480 × 480, 1 segundo, lido novamente com MoviePy.
- Streamlit AppTest iniciou sem exceções em português e apresentou pt-BR e pt-PT.
- Testes de provedores externos são opt-in: `MPT_RUN_LIVE_TESTS=1`. Não foram realizados testes reais de publicação TikTok/Instagram, de serviços pagos, de Redis remoto, de GPU NVIDIA ou de instalação em Windows.

## Limites e recomendações

O pacote google.generativeai emite aviso de descontinuação. A migração para um SDK atual requer validação real das chamadas Gemini. Redis usa o limite de concorrência por processo; não considere a fila uma garantia global em múltiplos workers/servidores sem uma arquitetura distribuída de execução. Não publique a interface Streamlit abertamente sem autenticação, limites de uso e proteção das credenciais.

A auditoria não substitui um teste de integração no ambiente final com os provedores e as configurações escolhidos.
