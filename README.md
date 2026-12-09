# Recorte automático de fotos de pacientes

Script de Photoshop 2025 (Windows y Mac) que endereza y recorta todas las fotos abiertas:
frente, frente con risa, perfiles, tres cuartos, basal, superior y perfil con regla.

- `app/recorte.py`: análisis (MediaPipe + OpenCV). Detecta la vista, calcula el giro y el recorte.
- `app/Recorte automatico.jsx`: script de Photoshop que exporta una copia chica, llama al análisis y aplica giro + recorte.
- `.github/workflows/build.yml`: arma los ejecutables para Windows y Mac (pestaña Actions → artefactos).

Instalación y uso: ver `app/LEEME.txt`.
