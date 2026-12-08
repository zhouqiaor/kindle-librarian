# -*- coding: utf-8 -*-
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import ConfigError, load_config


def base_env(**overrides):
    env = {
        "KINDLE_SMTP_PASSWORD": "auth-code-1234",
        "KINDLE_SMTP_USER": "sender@example.com",
        "KINDLE_ADDRESS": "yourname@kindle.com",
    }
    env.update(overrides)
    return env


class TestConfig(unittest.TestCase):

    def test_load_full_config_with_defaults(self):
        cfg = load_config(base_env())
        self.assertEqual(cfg.smtp_host, "smtp.126.com")
        self.assertEqual(cfg.smtp_port, 465)
        self.assertEqual(cfg.smtp_user, "sender@example.com")
        self.assertEqual(cfg.kindle_address, "yourname@kindle.com")
        self.assertEqual(cfg.search_timeout, 10)

    def test_missing_password_raises(self):
        env = base_env()
        del env["KINDLE_SMTP_PASSWORD"]
        with self.assertRaises(ConfigError):
            load_config(env)

    def test_missing_user_raises(self):
        env = base_env()
        del env["KINDLE_SMTP_USER"]
        with self.assertRaises(ConfigError):
            load_config(env)

    def test_bad_kindle_address_raises(self):
        with self.assertRaises(ConfigError):
            load_config(base_env(KINDLE_ADDRESS="yourname"))

    def test_bad_port_raises(self):
        with self.assertRaises(ConfigError):
            load_config(base_env(KINDLE_SMTP_PORT="abc"))
        with self.assertRaises(ConfigError):
            load_config(base_env(KINDLE_SMTP_PORT="0"))

    def test_overrides_take_effect(self):
        cfg = load_config(base_env(
            KINDLE_SMTP_HOST="smtp.example.com",
            KINDLE_SMTP_PORT="587",
            KINDLE_EBOOK_CONVERT=r"C:\fake\ebook-convert.exe",
            KINDLE_SEARCH_TIMEOUT="3",
        ))
        self.assertEqual(cfg.smtp_host, "smtp.example.com")
        self.assertEqual(cfg.smtp_port, 587)
        self.assertEqual(cfg.ebook_convert, r"C:\fake\ebook-convert.exe")
        self.assertEqual(cfg.search_timeout, 3)

    def test_subject_prefix_default_and_override(self):
        self.assertEqual(load_config(base_env()).email_subject_prefix,
                         "kindle-librarian")
        cfg = load_config(base_env(KINDLE_EMAIL_SUBJECT_PREFIX="my-lib"))
        self.assertEqual(cfg.email_subject_prefix, "my-lib")
        # 空值回退默认，避免主题出现孤立冒号
        cfg_blank = load_config(base_env(KINDLE_EMAIL_SUBJECT_PREFIX="  "))
        self.assertEqual(cfg_blank.email_subject_prefix, "kindle-librarian")

    def test_no_hardcoded_secret_in_source(self):
        """红线护栏（AGENTS.md：禁止硬编码 token/key）。

        双重检查，自身不得包含任何真实密钥字面量：
        1. 本机环境变量里的真实授权码，不得出现在任何工程文件中；
        2. 静态扫描：禁止 16 位以上且含数字的字母数字令牌样式字符串字面量
           （网易授权码形态；纯字母类名如 RecyclerListView 不误伤），
           fake/auth-code 测试值长度不符不受影响。
        """
        import re
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        real_secret = os.environ.get("KINDLE_SMTP_PASSWORD", "")
        token_re = re.compile(
            r"[\"'](?=[A-Za-z0-9]{16,}[\"'])(?=[A-Za-z0-9]*[0-9])"
            r"[A-Za-z0-9]+[\"']")
        for dirpath, dirs, files in os.walk(root):
            # 只扫工程源码：跳过点目录（.research-tmp/.pytest_cache 等临时取证/缓存）
            dirs[:] = [d for d in dirs if not d.startswith(".")
                       and d not in ("__pycache__", "_tmp")]
            for name in files:
                if not name.endswith((".py", ".md")):
                    continue
                path = os.path.join(dirpath, name)
                with open(path, encoding="utf-8") as f:
                    text = f.read()
                if len(real_secret) >= 12:
                    self.assertNotIn(
                        real_secret, text,
                        "%s 不得硬编码环境变量中的真实授权码" % name)
                for m in token_re.finditer(text):
                    self.fail(
                        "%s 出现疑似硬编码令牌 %s（密钥只能走环境变量）"
                        % (name, m.group(0)[:4] + "****"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
