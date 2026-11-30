# PDF para Markdown (texto nativo + OCR)

Converte todos os PDFs de uma pasta em arquivos `.md`, página por página:

- se a página tem texto nativo suficiente (padrão: 600 caracteres), usa o texto do próprio PDF (PyMuPDF);
- caso contrário, renderiza a página a 300 DPI e aplica OCR em português com o **Tesseract**;
- se o OCR falhar, a página é marcada como `> **OCR PENDENTE**`.

Cada página recebe um cabeçalho `<!-- página N | fonte: ... -->`. Ao final, o programa mostra um relatório com tamanhos, origem das páginas e estimativa de tokens (útil para enviar o texto a um LLM).

Os arquivos gerados ficam na subpasta `md_saida` da pasta de entrada. PDFs que já têm `.md` correspondente são ignorados, então dá para rodar o programa de novo sem reprocessar tudo.

---

## Requisitos

- Windows 10/11
- Python **3.10 ou superior** (testado com 3.12)
- Tesseract OCR com o idioma **português** (`por`)

Todos os passos abaixo funcionam **sem privilégio de administrador**.

---

## 1. Instalar o Python (se ainda não tiver)

1. Baixe o instalador em <https://www.python.org/downloads/windows/>.
2. Na primeira tela do instalador:
   - **desmarque** "Use admin privileges when installing py.exe";
   - marque **"Add python.exe to PATH"**;
   - clique em **"Install Now"** (instala em `%LOCALAPPDATA%\Programs\Python`, não exige admin).
3. Abra um **novo** PowerShell e confira:

   ```powershell
   python --version
   ```

---

## 2. Instalar o Tesseract

### Opção A — instalador, só para o seu usuário (recomendado)

1. Baixe o instalador para Windows mantido pela UB Mannheim:
   <https://github.com/UB-Mannheim/tesseract/wiki> (arquivo `tesseract-ocr-w64-setup-*.exe`).
2. Execute. Se o Windows pedir senha de administrador, cancele e use a **Opção B**.
3. Quando perguntado, escolha **"Install just for me"** (só para mim).
4. Na tela **"Choose Components"**, expanda **"Additional language data (download)"** e marque **Portuguese**.
5. Mantenha a pasta sugerida, normalmente:
   `C:\Users\<seu_usuario>\AppData\Local\Programs\Tesseract-OCR`

> O programa procura o Tesseract nesta pasta automaticamente, mesmo que ela não esteja no PATH.

### Opção B — sem instalador (pasta copiada)

Use se o instalador for bloqueado (por exemplo, em PC corporativo).

1. Em outro computador com o Tesseract instalado, copie a pasta `Tesseract-OCR` inteira (ou extraia o instalador `.exe` com o 7-Zip, que abre o arquivo como um `.zip`).
2. Cole-a numa pasta sua, por exemplo `C:\Users\<seu_usuario>\AppData\Local\Programs\Tesseract-OCR`.

### Idioma português (se faltar)

Se `por` não aparecer na lista de idiomas (veja a verificação abaixo):

1. Baixe `por.traineddata` em <https://github.com/tesseract-ocr/tessdata> (ou `tessdata_best`, mais preciso e mais lento).
2. Copie para a subpasta `tessdata` da instalação do Tesseract.

### Colocar o Tesseract no PATH do usuário (opcional)

Só é necessário se você instalou em uma pasta **diferente** de `%LOCALAPPDATA%\Programs\Tesseract-OCR`. Há três formas, todas sem admin; escolha uma.

**a) Pelo cmd (recomendado):** defina a variável `TESSERACT_CMD` com o caminho completo do executável (ajuste o caminho):

```bat
setx TESSERACT_CMD "C:\caminho\para\Tesseract-OCR\tesseract.exe"
```

> Não use `setx PATH ...` para isso: o comando pode truncar ou misturar o PATH do usuário com o do sistema.

**b) Pela janela do Windows:** tecle `Win + R`, cole `rundll32 sysdm.cpl,EditEnvironmentVariables` e dê Enter. Em **"Variáveis de usuário"**, edite `Path` → **Novo** → cole a pasta do Tesseract → OK.

**c) Pelo PowerShell** (se não estiver bloqueado):

```powershell
$dir = "C:\caminho\para\Tesseract-OCR"
$atual = [Environment]::GetEnvironmentVariable("Path", "User")
[Environment]::SetEnvironmentVariable("Path", "$atual;$dir", "User")
```

Qualquer que seja a forma, a mudança vale só para o **seu usuário**. Feche e abra o terminal depois.

### Verificar

No cmd ou no PowerShell:

```bat
tesseract --version
tesseract --list-langs
```

A lista deve conter `por`. Se o Tesseract não estiver no PATH, use o caminho completo. No cmd:

```bat
"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe" --list-langs
```

---

## 3. Criar o ambiente virtual e instalar as dependências

### Pelo Prompt de Comando (cmd), recomendado

Use o **cmd** sempre que o PowerShell estiver bloqueado (comum em PCs corporativos), por exemplo quando aparece "a execução de scripts foi desabilitada neste sistema". O cmd não depende de política de execução de scripts.

1. Abra o cmd: tecle `Win + R`, digite `cmd` e dê Enter.
2. Vá até a pasta do projeto (ajuste o caminho) e rode:

```bat
cd /d C:\caminho\para\ocr
python -m venv .venv
.venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Quando o ambiente está ativo, o prompt começa com `(.venv)`. Para sair dele: `deactivate`.

> Se `python` não for reconhecido, tente `py` no lugar (por exemplo, `py -m venv .venv`).

### Pelo PowerShell (alternativa)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Se o PowerShell recusar o `Activate.ps1`, você pode:

- usar o **cmd** (seção acima); ou
- liberar scripts **só para o seu usuário**: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` (algumas empresas bloqueiam isso por política de grupo); ou
- não ativar o ambiente e chamar o Python dele diretamente: `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`.

> O `requirements.txt` lista só as dependências diretas (`pymupdf`, `pillow`, `pytesseract`, `tiktoken`). O `pip` instala o restante automaticamente; o PyMuPDF 2.x traz junto pacotes maiores, como `onnxruntime` e `numpy`, então a instalação ocupa algumas centenas de MB.

---

## 4. Configurar

No início de [pdf_para_md.py](pdf_para_md.py), no bloco `CONFIGURAÇÃO LOCAL`, ajuste:

| Variável | Significado | Padrão |
|---|---|---|
| `INPUT_DIR` | Pasta com os PDFs | `C:\Users\...\Downloads` |
| `SUBFOLDER_NAME` | Subpasta de saída dos `.md` | `md_saida` |
| `DEFAULT_THRESHOLD` | Mínimo de caracteres nativos para dispensar o OCR | `600` |
| `OCR_LANGUAGE` | Idioma do Tesseract | `por` |
| `OCR_PSM` | Modo de segmentação de página do Tesseract | `3` |
| `RENDER_DPI` | Resolução usada no OCR | `300` |
| `DEFAULT_CLEAN_WHITESPACE` | Remove espaços e linhas em branco excedentes | `True` |
| `DEFAULT_JOIN_BROKEN_LINES` | Une linhas quebradas no meio da frase | `True` |

---

## 5. Executar

**No cmd (recomendado):**

```bat
cd /d C:\caminho\para\ocr
.venv\Scripts\activate.bat
python pdf_para_md.py
```

Ou, sem ativar o ambiente (funciona no cmd e no PowerShell):

```bat
.venv\Scripts\python.exe pdf_para_md.py
```

**No PowerShell**, com o ambiente ativado: `python pdf_para_md.py`.

**Duplo clique:** o projeto já traz o [executar.bat](executar.bat). Dois cliques nele rodam o programa com o Python do ambiente virtual, sem ativar nada e sem depender do PowerShell.

### Atalho na Área de Trabalho

1. Clique com o botão direito na Área de Trabalho → **Novo → Atalho**.
2. Clique em **Procurar…**, selecione o `executar.bat` na pasta do projeto e clique em **Avançar**.
3. Dê um nome (por exemplo, "PDF para Markdown") e clique em **Concluir**.

Para **fixar na barra de tarefas** ou no menu Iniciar, faça um ajuste antes, porque o Windows não fixa arquivos `.bat` diretamente:

1. Clique com o botão direito no atalho → **Propriedades**.
2. No campo **Destino**, acrescente `cmd /c ` antes do caminho já preenchido, ficando por exemplo `cmd /c "C:\caminho\para\ocr\executar.bat"`, e clique em OK.
3. Clique com o botão direito no atalho → **Fixar na barra de tarefas**.

Na mesma janela de Propriedades, **Alterar ícone…** troca o ícone do atalho.

O progresso aparece página por página; ao final, pressione Enter para fechar.

---

## Problemas comuns

| Mensagem | Solução |
|---|---|
| "A execução de scripts foi desabilitada neste sistema" (PowerShell) | Use o **cmd** (seções 3 e 5). |
| `Tesseract não encontrado` | Confira a seção 2: instale, coloque no PATH do usuário ou defina `TESSERACT_CMD`. Abra um novo terminal depois. |
| `Pacote de idioma 'por' não encontrado` | Copie `por.traineddata` para a pasta `tessdata` do Tesseract. |
| `Pasta de entrada não encontrada` | Ajuste `INPUT_DIR` no script. |
| Erro em um PDF específico | O arquivo pode estar corrompido, vazio ou protegido por senha; os demais continuam sendo processados. |
| Contagem de tokens marcada como "estimativa local" | O `tiktoken` precisa de internet na primeira execução para baixar o dicionário. Sem rede, o programa usa uma estimativa aproximada; a conversão não é afetada. |
