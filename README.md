# Voicemeeter Potato: `vbDateInst` / `vbCheckInst`

![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011-0078D6?style=flat-square&logo=windows)
![Python](https://img.shields.io/badge/Python-3.12%2B%2032--bit-3776AB?style=flat-square&logo=python&logoColor=white)
![Voicemeeter](https://img.shields.io/badge/Voicemeeter%20Potato-Auto--RVA-orange?style=flat-square)

Script que gera e renova sozinho o par `vbDateInst` / `vbCheckInst` no registro do Windows pro **Voicemeeter Potato**. O hash sai igualzinho ao nativo do `Voicemeeter8Setup.exe` (`FUN_00402940`), byte por byte.

> **Nota de consciência (ou falta dela):**
> Este projeto existe pra ajudar quem está sem grana no momento e precisa usar o Voicemeeter Potato sem ficar ouvindo o sermão de 10 segundos toda vez que abre o programa.
> Agora, se você tem condições e está usando isso todo dia pra trabalhar, fazer live ou produzir som: **para de miséria e faz o mínimo**. Uma licença oficial custa literalmente **10 dólares** (~um lanche) na [loja da VB-Audio](https://shop.vb-audio.com/) e libera o software pra sempre. Ajuda os caras que fizeram a ferramenta que você usa.

---

## Como usar (rápido)

1. Instala o **Python 3.12+ (32-bit)** (ex.: [Python 3.12.3 32-bit](https://www.python.org/ftp/python/3.12.3/python-3.12.3.exe)).
   > O `Voicemeeter8Setup.exe` é um binário PE 32-bit, por isso o Python tem que ser **32-bit** também.
2. Dá dois cliques em **`setup_e_rodar.bat`**. Ele pede admin sozinho (UAC), acha o Python 32-bit na máquina, instala o `pefile` se faltar, copia o `Voicemeeter8Setup.exe` da pasta de instalação e grava o `vbDateInst` / `vbCheckInst` novo no registro.
3. Reabre o Voicemeeter Potato e já era.

---

## Executável pronto (Release)

Não quer instalar Python? Soltei o **`voicemeeter_ativador.exe`** pronto na [página de releases](https://github.com/pedrofoggiato/voicemeeter-potato-desbloqueio/releases): baixa, roda como Administrador (ele já pede elevação sozinho) e reabre o Voicemeeter Potato.

Quer recompilar do código? Python 3.12 32-bit:

```powershell
py -3.12-32 -m pip install pyinstaller pefile
py -3.12-32 -m PyInstaller --onefile --uac-admin --icon app.ico --name voicemeeter_ativador launcher.py
```

Sai em `dist\voicemeeter_ativador.exe`.

---

## Compatibilidade entre versões

O `voicemeeter_hash_native.py` tem **auto-detecção de RVA** (`_resolve_rvas`) pra não depender dos offsets fixos:

- Se os offsets padrão não baterem com a versão do `Voicemeeter8Setup.exe` instalada (`3.1.2.2`, `3.1.3.0` ou a que lançarem depois), o script procura a assinatura de `FUN_00402940` no PE e descobre os endereços das variáveis globais sozinho.

---

## Comandos manuais

Use o seu `python.exe` 32-bit (ou `py -3.12-32`):

| Comando | Descrição |
|---|---|
| `python.exe voicemeeter_genius.py extract` | Lê `vbDateInst`, `vbCheckInst` e `UninstallString` do Registro |
| `python.exe voicemeeter_genius.py backup` | Salva o par atual num backup JSON em `backups\` |
| `python.exe voicemeeter_genius.py restore backups\<arquivo>.json --yes` | Restaura o par de um backup (como Admin; sem `--yes` só mostra o plano) |
| `python.exe voicemeeter_genius.py diagnose --dump dump.txt` | Salva o diagnose num arquivo já redigido, pra colar em issue |
| `python.exe voicemeeter_genius.py validate --from-registry` | Confere se o gerador reproduz o hash do Registro byte-for-byte |
| `python.exe voicemeeter_genius.py now` | Gera e exibe um par novo para o horário atual |
| `python.exe voicemeeter_genius.py diagnose` | Diagnóstico completo (Python, disco, EXE, Registro e log) |
| `python.exe voicemeeter_autostart.py --fresh` | Grava a data/hash atual direto no Registro *(requer Admin)* |

---

## Renovação automática no logon (opcional)

- **Pra ativar:** roda o `install_autostart.bat` **como Administrador** (cria a tarefa `VoicemeeterAutogen` no agendador de tarefas, rodando como `SYSTEM` a cada logon).
- **Pra desativar:** roda o `uninstall_autostart.bat` **como Administrador**.
- **Log:** fica em `voicemeeter_autostart.log`, na mesma pasta.
- **Backup:** antes de gravar um par novo, o autostart salva o par atual em `backups\` (só quando muda de verdade; se não lembrar, ele nem toca no registro). Pra voltar atrás: `voicemeeter_genius.py restore <arquivo> --yes` como Administrador.

---

## Estrutura do projeto

```text
.
├── setup_e_rodar.bat              # setup completo, já grava no registro
├── launcher.py                    # executável da release (tela + ativação)
├── app.ico                        # ícone do executável
├── voicemeeter_genius.py          # CLI principal
├── voicemeeter_hash_native.py     # loader do PE 32-bit + auto-detecção de RVA
├── voicemeeter_autostart.py       # grava no registro + log
├── voicemeeter_query_local870.py  # lê label/serial do disco do sistema
├── fun_00402940.py                # hash nativo (FUN_00402940)
├── fun_0040fe70.py                # monta o buffer XOR
├── fun_00410760.py                # calcula a seed de data
├── install_autostart.bat          # registra a tarefa no agendador
└── uninstall_autostart.bat        # remove a tarefa
```

---

## Preview

<table>
  <tr>
    <td><img src="assets/preview_progress.png" alt="Execução em andamento"></td>
    <td><img src="assets/preview_done.png" alt="Ativação concluída"></td>
  </tr>
</table>

---

## Problemas comuns

- **Ainda aparece a contagem ao abrir:** fecha o Voicemeeter de vez (inclusive da bandeja do sistema) e abre de novo depois de rodar o `setup_e_rodar.bat`.
- **Erro `WinError 193`:** rodou com Python 64-bit, né. Instala o **32-bit** e roda de novo.
- **Erro de permissão no registro:** roda o `setup_e_rodar.bat` ou o `voicemeeter_autostart.py --fresh` como Administrador.
