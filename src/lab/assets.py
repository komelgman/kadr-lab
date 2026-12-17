"""Public assets are an explicit allowlist, independent of cwd."""
from pathlib import Path
ROOT=Path(__file__).resolve().parent
ASSETS={
    '/':(ROOT/'web/index.html','text/html'),
    '/style.css':(ROOT/'web/style.css','text/css'),
    '/app.js':(ROOT/'web/app.js','text/javascript'),
    '/bootstrap.js':(ROOT/'web/bootstrap.js','text/javascript'),
    '/execution.js':(ROOT/'web/execution.js','text/javascript'),
    '/participants.js':(ROOT/'features/participants/web/details.js','text/javascript'),
    '/waiting.js':(ROOT/'features/waiting/web/details.js','text/javascript'),
    '/playback.js':(ROOT/'features/playback/web/playback.js','text/javascript'),
    '/tracks.js':(ROOT/'features/playback/web/tracks.js','text/javascript'),
    '/studio.js':(ROOT/'features/playback/web/studio.js','text/javascript'),
    '/studio.css':(ROOT/'features/playback/web/studio.css','text/css'),
    '/settings.js':(ROOT/'features/settings/web/settings.js','text/javascript'),
    '/experiments.js':(ROOT/'features/experiments/web/experiments.js','text/javascript'),
    '/experiment-runtime.js':(ROOT/'features/experiments/web/runtime.js','text/javascript'),
    '/evaluation.js':(ROOT/'features/evaluation/web/evaluation.js','text/javascript'),
    '/processing.js':(ROOT/'features/processing/web/processing.js','text/javascript'),
    '/continuous.js':(ROOT/'features/processing/web/continuous.js','text/javascript'),
    '/subtitles.js':(ROOT/'features/subtitles/web/subtitles.js','text/javascript'),
    '/history.js':(ROOT/'features/history/web/history.js','text/javascript'),
    '/history-audio.js':(ROOT/'features/history/web/history-audio.js','text/javascript'),
    '/history-filters.js':(ROOT/'features/history/web/history-filters.js','text/javascript'),
}
