# Baribudos Studio - Checklist Técnico Final

## Backend
- `python -m venv .venv`
- instalar `requirements.txt`
- instalar os pacotes de sistema listados em `deploy/system-packages.txt` (Debian/Ubuntu: `xargs -a deploy/system-packages.txt sudo apt-get install -y`)
- validar `python deploy/check_runtime.py`
- arrancar `python deploy/start-backend.py`
- abrir:
  - `/api/health`
  - `/api/diagnostics`
  - `/docs`

## Dependências que devem estar OK
- Python
- FFmpeg
- FFprobe
- eSpeak-NG (fallback de desenvolvimento; nunca voz final)
- Node
- npm

**Nota de áudio:** o TTS `system_tts` baseado em eSpeak é exclusivamente fallback de desenvolvimento. Em produção é recusado; audiobook final exige provider/voz final aprovados.

## Dados base
- existe pelo menos 1 utilizador editorial
- existe pelo menos 1 IP
- existe pelo menos 1 projeto
- o projeto tem `illustration_path`
- branding principal carregado
- canons da saga presentes

## Pipeline por projeto
1. Criar / abrir projeto
2. Confirmar `illustration_path`
3. Executar Factory
4. Confirmar outputs:
   - cover
   - epub
   - audiobook
   - video
5. Preencher comercial
6. Validar readiness
7. Validar integrity
8. Congelar publication package
9. Marcar ready for publish
10. Executar smoke test
11. Publicar

## Frontend
- `cd client/mobile-app`
- `npm install`
- `npm run dev`
- validar login
- validar dashboard
- validar IP creator
- validar saga runtime panel
- validar factory
- validar outputs
- validar smoke test panel

## Android
- `npm run android:build`
- `npx cap open android`
- build APK no Android Studio
- validar API base para o IP local do PC

## Critérios de aprovação
- backend sem stacktrace
- diagnostics coerente
- project integrity sem missing files
- readiness pelo menos yellow
- smoke test OK
- publish gate funcional
