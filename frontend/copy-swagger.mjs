import { copyFileSync } from "node:fs";
for (const f of ["swagger-ui.css", "swagger-ui-bundle.js"]) copyFileSync(`node_modules/swagger-ui-dist/${f}`, `dist/swagger/${f}`);
