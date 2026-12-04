import pytest
import typer
from src.cli import REPO_SITES, app, find_site
from src.crawler.config import SiteConfig
from typer.testing import CliRunner

runner = CliRunner()


def describe_cli():
    def it_lists_both_commands():
        result = runner.invoke(app, ["--help"])
        assert result.exit_code == 0
        assert "crawl" in result.stdout
        assert "serve" in result.stdout

    def it_rejects_a_missing_site_file(tmp_path):
        result = runner.invoke(app, ["crawl", str(tmp_path / "nope.toml")])
        assert result.exit_code != 0


def describe_crawl_command():
    def it_crawls_and_prints_a_summary(site, tmp_path):
        site_file = tmp_path / "local.toml"
        site_file.write_text(
            f'name = "local"\nstart_urls = ["{site.url}/a"]\nbrowser = "never"\n[limits]\ndelay = 0.0\n'
        )
        result = runner.invoke(app, ["crawl", str(site_file), "--data-dir", str(tmp_path), "--ignore-robots"])
        assert result.exit_code == 0, result.output
        assert f"status: {tmp_path / 'local' / 'status.csv'}" in result.stdout
        assert result.stdout.strip().endswith("done=2")
        assert site.hits["/robots.txt"] == 0

    def it_requeues_a_status_from_the_command_line(site, tmp_path):
        site.pages["/start"] = "<html><body><p>start</p><a href='/ip'>ip</a></body></html>"
        site_file = tmp_path / "local.toml"
        site_file.write_text(
            f'name = "local"\nstart_urls = ["{site.url}/start"]\nbrowser = "never"\n'
            '[limits]\ndelay = 0.0\n[block]\nip_phrases = ["IP заблокирован"]\n'
        )
        args = ["crawl", str(site_file), "--data-dir", str(tmp_path)]
        assert "ip_blocked=1" in runner.invoke(app, args).stdout
        result = runner.invoke(app, [*args, "--requeue", "ip_blocked"])
        assert "requeued 1 ip_blocked pages" in result.stdout
        assert site.hits["/ip"] == 2


def write_site(folder, name, url):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.toml"
    path.write_text(f'name = "{name}"\nstart_urls = ["{url}/a"]\nbrowser = "never"\n[limits]\ndelay = 0.0\n')
    return path


def describe_site_lookup():
    def it_takes_an_existing_path_first(tmp_path):
        path = write_site(tmp_path, "local", "https://x.test")
        assert find_site(str(path)) == path

    def it_finds_a_name_in_the_home_sites_folder(homes):
        path = write_site(homes / "home" / "sites", "httpx-docs", "https://x.test")
        assert find_site("httpx-docs") == path

    def it_falls_back_to_the_repo_sites_folder():
        assert find_site("httpx-docs") == REPO_SITES / "httpx-docs.toml"

    def it_lists_where_it_looked(homes):
        with pytest.raises(typer.BadParameter) as error:
            find_site("no-such-site")
        assert str(homes / "home" / "sites" / "no-such-site.toml") in str(error.value)
        assert str(REPO_SITES / "no-such-site.toml") in str(error.value)
        assert runner.invoke(app, ["import", "no-such-site", str(homes)]).exit_code == 2

    def it_crawls_a_site_by_name_into_the_data_home(site, homes):
        write_site(homes / "home" / "sites", "local", site.url)
        result = runner.invoke(app, ["crawl", "local", "--ignore-robots", "--max-pages", "1"])
        assert result.exit_code == 0, result.output
        assert result.stdout.strip().endswith("done=1")
        assert (homes / "home" / "data" / "local" / "crawl.db").exists()

    def it_imports_by_name(site, homes):
        write_site(homes / "home" / "sites", "local", site.url)
        saved = homes / "saved"
        saved.mkdir()
        result = runner.invoke(app, ["import", "local", str(saved)])
        assert result.exit_code == 0, result.output


def describe_site_data_dir():
    def it_resolves_a_relative_data_dir_against_the_site_file(tmp_path):
        path = tmp_path / "sites" / "local.toml"
        path.parent.mkdir()
        path.write_text('name = "local"\nstart_urls = ["https://x.test/"]\ndata_dir = "../out"\n')
        assert SiteConfig.load(path).output_dir == tmp_path / "sites" / ".." / "out" / "local"

    def it_keeps_an_absolute_data_dir(tmp_path):
        path = tmp_path / "local.toml"
        absolute = tmp_path / "abs"
        path.write_text(f'name = "local"\nstart_urls = ["https://x.test/"]\ndata_dir = "{absolute}"\n')
        assert SiteConfig.load(path).data_dir == absolute

    def it_defaults_to_the_data_folder_of_the_home(monkeypatch, tmp_path):
        monkeypatch.setenv("SITEGRAB_HOME", str(tmp_path))
        assert SiteConfig(name="x", start_urls=["https://x.test/"]).output_dir == tmp_path / "data" / "x"

    def it_puts_the_home_in_the_user_folder_by_default(monkeypatch, tmp_path):
        monkeypatch.delenv("SITEGRAB_HOME")
        monkeypatch.setenv("HOME", str(tmp_path))
        config = SiteConfig(name="x", start_urls=["https://x.test/"])
        assert config.output_dir == tmp_path / ".sitegrab" / "data" / "x"
