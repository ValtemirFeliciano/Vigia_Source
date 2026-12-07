from pathlib import Path

aqui = Path(__file__).parent
modelo_txt = (aqui / "modelo.html").read_text(encoding="utf-8")
mock_txt = (aqui / "mock.js").read_text(encoding="utf-8")

# 1. Versão offline com Mock injetado
pagina_mock = modelo_txt.replace("/*__MOCK__*/", mock_txt)
(aqui / "painel_vigia_v2.html").write_text(pagina_mock, encoding="utf-8")
(aqui.parent / "painel_senjo_v2.html").write_text(pagina_mock, encoding="utf-8")
dist_dir = aqui.parent / "dist"
dist_dir.mkdir(parents=True, exist_ok=True)
(dist_dir / "painel_vigia_v2.html").write_text(pagina_mock, encoding="utf-8")

# 2. Versão de produção limpa (sem mock) para o servidor Senjo
pagina_prod = modelo_txt.replace("/*__MOCK__*/", "")
static_prod = aqui.parent.parent / "backend" / "static" / "index.html"
static_prod.parent.mkdir(parents=True, exist_ok=True)
static_prod.write_text(pagina_prod, encoding="utf-8")

# 3. Espelho no diretório scratch do deploy, se acessível
scratch_deploy = Path(r"c:\Users\ValtemirJunior\.gemini\antigravity\scratch\fly_automation\scratch\index.html")
if scratch_deploy.parent.exists():
    scratch_deploy.write_text(pagina_prod, encoding="utf-8")

print(f"ok! Mock: {len(pagina_mock):,} bytes | Produção: {len(pagina_prod):,} bytes")
