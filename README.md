# Voicemeeter Potato: `vbDateInst` / `vbCheckInst`

**Português** | [English](README.en.md)

![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011-0078D6?style=flat-square&logo=windows)
![Python](https://img.shields.io/badge/Python-3.12%2B%2032--bit-3776AB?style=flat-square&logo=python&logoColor=white)
![Voicemeeter](https://img.shields.io/badge/Voicemeeter%20Potato-Auto--RVA-orange?style=flat-square)

Esse projeto gera e renova automaticamente o par `vbDateInst` / `vbCheckInst` no Registro do Windows para o **Voicemeeter Potato**.

A parte interessante é que o hash não é simplesmente inventado ou reproduzido por aproximação: o projeto localiza e executa a rotina nativa `FUN_00402940`, presente no `Voicemeeter8Setup.exe`.

Tudo isso em Python, com análise do executável PE e integração com APIs do Windows.

> **Nota de consciência (ou falta dela):**
>
> Este projeto existe pra ajudar quem está sem grana no momento e precisa usar o Voicemeeter Potato sem ficar ouvindo o sermão de 10 segundos toda vez que abre o programa.
>
> Agora, se você tem condições e está usando isso todo dia pra trabalhar, fazer live ou produzir som: **para de miséria e faz o mínimo**. Uma licença oficial custa aproximadamente **10 dólares** na [loja da VB-Audio](https://shop.vb-audio.com/) e libera o software pra sempre. Ajuda os caras que fizeram a ferramenta que você usa.

---

## Como usar (rápido)

1. Instala o **Python 3.12+ (32-bit)** (ex.: [Python 3.12.3 32-bit](https://www.python.org/ftp/python/3.12.3/python-3.12.3.exe)).
   > O `Voicemeeter8Setup.exe` é um binário PE 32-bit, por isso o Python também precisa ser **32-bit**.
2. Dá dois cliques em **`setup_e_rodar.bat`**. Ele pede administrador pelo UAC, procura o Python 32-bit na máquina, instala o `pefile` se faltar, copia o `Voicemeeter8Setup.exe` da pasta de instalação e executa a atualização dos valores no Registro.
3. Fecha e abre novamente o Voicemeeter Potato.

Pronto.

---

## Executável pronto (Release)

Não quer instalar Python? Deixei o **`voicemeeter_ativador.exe`** pronto na [página de releases](https://github.com/pedrofoggiato/voicemeeter-potato-desbloqueio/releases).

> Interface automática em **PT-BR** ou **EN** conforme o idioma do Windows.

É só baixar e executar como Administrador. O próprio programa solicita elevação quando necessário.

Quer recompilar do código? Você vai precisar do Python 3.12 32-bit:

```powershell
py -3.12-32 -m pip install pyinstaller pefile
py -3.12-32 -m PyInstaller --onefile --uac-admin --icon assets\app.ico --paths core --name voicemeeter_ativador launcher.py
```

O executável será gerado em `dist\voicemeeter_ativador.exe`.

---

## Compatibilidade entre versões

O `voicemeeter_hash_native.py` possui **auto-detecção de RVA** (`_resolve_rvas`) para reduzir a dependência de offsets fixos.

Atualmente, existem offsets conhecidos para as versões `3.1.2.2` e `3.1.3.0`.

Quando os offsets conhecidos não correspondem ao instalador encontrado, o script tenta localizar a assinatura de `FUN_00402940` no PE e resolver os endereços das variáveis globais.

Isso ajuda a lidar com mudanças entre versões, mas não garante compatibilidade com qualquer atualização futura. Se a estrutura interna do executável mudar, pode ser necessário ajustar a detecção.

---

## Comandos manuais

Use o seu `python.exe` 32-bit (ou `py -3.12-32`):

| Comando | Descrição |
|---|---|
| `python.exe voicemeeter_genius.py extract` | Lê `vbDateInst`, `vbCheckInst` e `UninstallString` do Registro |
| `python.exe voicemeeter_genius.py backup` | Salva os valores atuais em um backup JSON na pasta `backups\` |
| `python.exe voicemeeter_genius.py restore backups\<arquivo>.json --yes` | Restaura os valores de um backup (como Admin; sem `--yes` só mostra o plano) |
| `python.exe voicemeeter_genius.py diagnose --dump dump.txt` | Salva o diagnóstico em um arquivo redigido, pronto para compartilhar em uma issue |
| `python.exe voicemeeter_genius.py validate --from-registry` | Confere se o gerador reproduz o hash do Registro byte por byte |
| `python.exe voicemeeter_genius.py now` | Gera e exibe um novo par para o horário atual |
| `python.exe voicemeeter_genius.py diagnose` | Faz um diagnóstico do Python, disco, EXE, Registro e log |
| `python.exe voicemeeter_autostart.py --fresh` | Atualiza os valores no Registro (requer Admin) |

---

## Renovação automática no logon (opcional)

Se você não quiser executar o script manualmente toda vez, existe uma opção de renovação automática.

- **Pra ativar:** roda o `install_autostart.bat` como Administrador. Ele cria a tarefa `VoicemeeterAutogen` no Agendador de Tarefas, executada como `SYSTEM` a cada logon.
- **Pra desativar:** roda o `uninstall_autostart.bat` como Administrador.
- **Log:** fica em `voicemeeter_autostart.log`, na mesma pasta.
- **Backup:** antes de gravar um par novo, o autostart salva os valores anteriores em `backups\`. Isso só acontece quando existe uma mudança real; se os valores já estiverem corretos, ele não toca no Registro.

Se precisar voltar atrás, use:

```powershell
python.exe voicemeeter_genius.py restore backups\<arquivo>.json --yes
```

Execute como Administrador.

## Preview

<table>
  <tr>
    <td><img src="assets/preview_progress.png" alt="Execução em andamento"></td>
    <td><img src="assets/preview_done.png" alt="Execução concluída"></td>
  </tr>
</table>

---

---

## Estrutura do projeto

```text
.
├── launcher.py                    # executável da release (tela + ativação)
├── voicemeeter_genius.py          # CLI principal
├── voicemeeter_autostart.py       # atualização no Registro + log
├── setup_e_rodar.bat              # setup completo
├── install_autostart.bat          # registra a tarefa no agendador
├── uninstall_autostart.bat        # remove a tarefa
├── assets/
│   └── app.ico                    # ícone do executável
├── core/                          # RVA, payload, backup e módulos auxiliares
└── tests/                         # testes automatizados
```

---

## Problemas comuns

- **Ainda aparece a contagem ao abrir:** fecha o Voicemeeter completamente (inclusive na bandeja do sistema) e abre novamente depois de executar o `setup_e_rodar.bat`.
- **Erro `WinError 193`:** rodou com Python 64-bit, né. Instala a versão **32-bit** e tenta novamente.
- **Erro de permissão no Registro:** executa o `setup_e_rodar.bat` ou o `voicemeeter_autostart.py --fresh` como Administrador.

---

## Aviso

Este é um projeto independente, sem vínculo oficial com a VB-Audio.

Foi feito por curiosidade técnica e necessidade pessoal. No caminho, acabou virando um estudo prático de engenharia reversa, análise de executáveis PE, Assembly x86, `ctypes` e APIs do Windows.

Se o projeto te ajudou e você tem condições de comprar uma licença, considere apoiar a VB-Audio.

**Feito por Pedro Foggiato.**
