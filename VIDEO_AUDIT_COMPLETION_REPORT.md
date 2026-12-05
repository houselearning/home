# HouseLearning Video Audit Completion Report

Audit workbook: `/Volumes/Other Storage/GitHub Projects/HouseLearning_Lesson_Video_Audit.xlsx`

## Final Workbook Totals

- Detail rows: 1,286
- Available YouTube (oEmbed): 338
- Engine demo available: 919
- External embed unchecked: 1
- No video source detected: 28
- Placeholder: 0
- Local asset missing: 0
- Unavailable (oEmbed): 0
- Mixed availability: 0
- Grade sections: Kindergarten through Grade 12, plus Ungraded / Interactive
- Workbook row reconciliation: 1,286 detail rows match the inventory

## Remaining Statuses

### External embed unchecked

- `alert-autofix-95/math/grade4/factors-multiples.html`

### No video source detected

The 28 routes are listed below by repository and grade:

- Kindergarten, both repositories: comparing sizes, counting 11 to 20, counting by 2s, counting to 10, days of the week, introduction to zero, picture addition, shapes and colors, simple patterns, sorting objects (20 routes total).
- `alert-autofix-95`, Grade 3: `math/grade3/word-problems-md.html`
- `alert-autofix-95`, Grade 4: `math/grade4/geometry-angles-lines.html`
- `alert-autofix-95`, Grade 5: `math/grade5/coordinate-plane.html`, `math/grade5/intro-percentages.html`, `math/grade5/multiply-divide-decimals.html`, `math/grade5/pemdas.html`, `math/grade5/volume-cubes.html`, `math/grade5/surface-area-cubes.html`

These routes have no direct video source and are not classified as broken or missing local media.

## Engine Capabilities Added

- Dynamic `?video=<slug>&grade=<grade>` procedural routes
- Topic-specific math, science, computer science, and general scripts
- Hook, concept, perspective, misconception, and application scenes
- Procedural Canvas scenes, grid and particle textures, perspective models, and zoom
- Camera zoom control
- Cinematic, crossfade, and direct-cut transition presets
- Browser speech with preferred local voices and host/expert narrator settings
- Narration, music, effects, and overall volume controls
- Local privacy-conscious analytics and visible session event summary
- Procedural WebM export flow with generated filenames
- Responsive 16:9 player and mobile control layout
- Localhost preview routing to the engine server without changing production-relative routes

## Verification

- Video Engine tests: 9/9 passed
- Audit workbook live oEmbed check: 160 unique YouTube IDs checked
- Workbook reconciliation: 1,286/1,286 detail rows
- HouseLearning sitemap: 1,277 HTML pages checked
- Same-site file links: 4,815 checked, 0 broken
- Python audit generator syntax: passed
- Editor diagnostics for touched engine and shell files: no errors
- Browser desktop rounding route: passed; title, 1:05 duration, play state, and nonblank Canvas confirmed
- Browser mobile rounding route: passed; 390 px viewport and 385 px body width confirmed
- Representative cell structure and fractions routes: topic-specific copy confirmed
- Local iframe routing: rounding shell now resolves to `http://localhost:8102/video-engine/?video=rounding`
- Pythagorean signed-in test route: loaded and export intent was logged; the 455,125-byte WebM fallback returned HTTP 200
- Browser automation did not observe a downloadable file event for the fallback click, so the native download prompt remains externally limited by browser automation and media permissions

## Files Changed

Main implementation areas:

- `houselearning-home/tools/build_lesson_video_audit.py`
- `houselearning-home/math/interactive-video.js`
- `houselearning-home/math/lesson-shell.js`
- `houselearning-home/math/upper-grade-shell.js`
- `houselearning-home/science/science-shell.js`
- `houselearning-home/math/interactive/*.html`
- `houselearning-home/science/interactive/*.html`
- `alert-autofix-95/math/interactive-video.js`
- `alert-autofix-95/math/lesson-shell.js`
- `alert-autofix-95/math/upper-grade-shell.js`
- `alert-autofix-95/science/science-shell.js`
- `alert-autofix-95/math/interactive/*.html`
- `alert-autofix-95/science/interactive/*.html`
- `video-engine/index.html`
- `video-engine/src/styles.css`
- `video-engine/src/main.js`
- `video-engine/src/renderer/CanvasRenderer.js`
- `video-engine/src/scenes/ProceduralScene.js`
- `video-engine/src/definitions/proceduralCatalog.js`
- `HouseLearning_Lesson_Video_Audit.xlsx`

## External and Native Limitations

- YouTube topic match and iframe playback are not guaranteed solely by oEmbed metadata.
- Browser TTS voice quality and available voice names depend on the operating system and browser.
- The external embed at `math/grade4/factors-multiples.html` was not checked automatically.
- Native Swift/C# app playback and external Firebase/auth behavior require platform-specific runtime verification outside this web audit.
- Real media export quality depends on browser MediaRecorder codec support and signed-in Firebase availability.
- Local analytics remain on-device and are not a server dashboard.
