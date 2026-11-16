"""Kiểm thử phần "Việc dev" của báo cáo sáng (đọc tasks/*.md, không gọi LLM/mạng).

Chạy: python3 -m unittest discover -s services/ops -p 'test_*.py'
Mọi tệp đều nằm trong thư mục tạm của test; không đọc tasks/ thật của repo.
"""
import os
import pathlib
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import dev_progress  # noqa: E402
from dev_progress import (  # noqa: E402
    DEFAULT_TASKS_DIR,
    MAX_FILE_BYTES,
    MAX_ITEMS,
    MAX_TITLE_CHARS,
    TASKS_DIR_ENV,
    build_dev_progress_section,
    dev_progress_section_from_env,
    load_tasks,
    parse_front,
)


def task_text(
    task_id="T001",
    title="Việc thử",
    status="ready",
    stream="S1",
    criteria=(),
):
    lines = [
        "---",
        f"id: {task_id}",
        f'title: "{title}"',
        f"stream: {stream}",
        f"status: {status}",
        "---",
        "",
        "## Mục tiêu và đầu ra",
        "Mô tả ngắn.",
        "",
        "## Tiêu chí nghiệm thu",
    ]
    lines += [f"- [ ] {text}" for text in criteria]
    return "\n".join(lines) + "\n"


class ParseFrontTest(unittest.TestCase):
    def test_reads_flat_metadata_and_unquotes_title(self):
        meta, body = parse_front(
            '---\nid: T007\ntitle: "Có ngoặc kép"\nstatus: ready\n---\nThân\n'
        )

        self.assertEqual(meta["id"], "T007")
        self.assertEqual(meta["title"], "Có ngoặc kép")
        self.assertEqual(meta["status"], "ready")
        self.assertEqual(body.strip(), "Thân")

    def test_missing_frontmatter_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_front("# Không có frontmatter\n")

    def test_unclosed_frontmatter_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_front("---\nid: T001\nstatus: ready\n")


class LoadTasksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)

    def write(self, name, text):
        (self.root / name).write_text(text, encoding="utf-8")

    def test_loads_valid_tasks_sorted_by_id(self):
        self.write("T002-b.md", task_text("T002", "Việc B", "inbox"))
        self.write("T001-a.md", task_text("T001", "Việc A", "xong"))

        tasks = load_tasks(self.root)

        self.assertEqual([task.id for task in tasks], ["T001", "T002"])
        self.assertEqual(tasks[0].status, "xong")

    def test_ids_sort_numerically_not_lexically(self):
        self.write("T1000-b.md", task_text("T1000", "Việc lớn", "ready"))
        self.write("T999-a.md", task_text("T999", "Việc nhỏ", "ready"))

        tasks = load_tasks(self.root)

        self.assertEqual([task.id for task in tasks], ["T999", "T1000"])

    def test_symlink_is_skipped(self):
        target = self.root / "target.txt"
        target.write_text(task_text("T002", "Qua symlink", "ready"), encoding="utf-8")
        (self.root / "T002-link.md").symlink_to(target)
        self.write("T001-a.md", task_text("T001", "Việc thật", "ready"))

        tasks = load_tasks(self.root)

        self.assertEqual([task.id for task in tasks], ["T001"])

    def test_file_over_the_size_limit_is_skipped(self):
        self.write("T001-a.md", task_text("T001", "Việc thật", "ready"))
        self.write(
            "T002-big.md",
            task_text("T002", "Việc quá lớn", "ready") + "#" * MAX_FILE_BYTES,
        )

        tasks = load_tasks(self.root)

        self.assertEqual([task.id for task in tasks], ["T001"])

    @unittest.skipUnless(hasattr(os, "mkfifo"), "cần os.mkfifo")
    def test_fifo_is_skipped_without_blocking(self):
        os.mkfifo(self.root / "T002-fifo.md")
        self.write("T001-a.md", task_text("T001", "Việc thật", "ready"))

        result = []
        thread = threading.Thread(
            target=lambda: result.append(load_tasks(self.root)), daemon=True
        )
        thread.start()
        thread.join(2)

        self.assertFalse(thread.is_alive(), "load_tasks bị chặn bởi FIFO")
        self.assertEqual([task.id for task in result[0]], ["T001"])

    def test_skips_invalid_status_id_and_malformed_files(self):
        self.write("T001-a.md", task_text("T001", "Hợp lệ", "ready"))
        self.write("T002-b.md", task_text("T002", "Sai trạng thái", "moi"))
        self.write("T003-c.md", task_text("ABC", "Sai id", "ready"))
        self.write("T004-d.md", "# thiếu frontmatter\n")
        self.write("T005-e.md", task_text("T005", "", "ready"))
        self.write("not-a-task.txt", "id: T006\nstatus: ready\n")

        tasks = load_tasks(self.root)

        self.assertEqual([task.id for task in tasks], ["T001"])

    def test_duplicate_ids_keep_the_first_sorted_file(self):
        self.write("T001-a.md", task_text("T001", "Bản A", "ready"))
        self.write("T001-b.md", task_text("T001", "Bản B", "xong"))

        tasks = load_tasks(self.root)

        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].title, "Bản A")

    def test_missing_directory_is_an_error(self):
        with self.assertRaises(dev_progress.DevProgressError):
            load_tasks(self.root / "missing")

    def test_path_that_is_a_file_is_an_error(self):
        path = self.root / "tasks.md"
        path.write_text("không phải thư mục", encoding="utf-8")

        with self.assertRaises(dev_progress.DevProgressError):
            load_tasks(path)

    def test_empty_directory_is_unavailable(self):
        section = dev_progress.section_from_directory(self.root)

        self.assertEqual(section, {"available": False})


class BuildSectionTest(unittest.TestCase):
    def task(self, task_id, status="ready", title=None, criteria=()):
        return dev_progress.DevTask(
            id=task_id,
            title=title or f"Việc {task_id}",
            status=status,
            waiting_on_director=False,
        )

    def test_counts_done_over_total(self):
        section = build_dev_progress_section(
            [
                self.task("T001", "xong"),
                self.task("T002", "xong"),
                self.task("T003", "ready"),
            ]
        )

        self.assertTrue(section["available"])
        self.assertEqual(section["done"], 2)
        self.assertEqual(section["total"], 3)
        self.assertEqual([item["id"] for item in section["items"]], ["T003"])

    def test_items_order_by_status_then_id(self):
        section = build_dev_progress_section(
            [
                self.task("T010", "inbox"),
                self.task("T006", "ready"),
                self.task("T004", "dang-lam"),
                self.task("T002", "cho-duyet"),
                self.task("T011", "dang-lam"),
            ]
        )

        self.assertEqual(
            [item["id"] for item in section["items"]],
            ["T002", "T004", "T011", "T006", "T010"],
        )

    def test_items_order_ids_numerically(self):
        section = build_dev_progress_section(
            [self.task("T1000", "inbox"), self.task("T999", "inbox")]
        )

        self.assertEqual([item["id"] for item in section["items"]], ["T999", "T1000"])

    def test_items_are_capped_and_the_rest_counted(self):
        tasks = [self.task(f"T{index:03d}", "inbox") for index in range(1, 9)]

        section = build_dev_progress_section(tasks)

        self.assertEqual(len(section["items"]), MAX_ITEMS)
        self.assertEqual(section["remaining"], 3)

    def test_blocked_tasks_are_skipped_while_other_open_work_exists(self):
        section = build_dev_progress_section(
            [
                self.task("T001", "bi-chan"),
                self.task("T002", "xong"),
                self.task("T003", "inbox"),
            ]
        )

        self.assertEqual([item["id"] for item in section["items"]], ["T003"])

    def test_blocked_tasks_are_shown_when_nothing_else_is_open(self):
        section = build_dev_progress_section(
            [self.task("T001", "xong"), self.task("T002", "bi-chan")]
        )

        self.assertEqual([item["id"] for item in section["items"]], ["T002"])

    def test_titles_are_shortened(self):
        section = build_dev_progress_section(
            [self.task("T001", "inbox", title="x" * 500)]
        )

        self.assertLessEqual(len(section["items"][0]["title"]), MAX_TITLE_CHARS)
        self.assertTrue(section["items"][0]["title"].endswith("…"))


class WaitingOnDirectorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)

    def write(self, name, text):
        (self.root / name).write_text(text, encoding="utf-8")

    def test_approval_status_and_unchecked_director_criteria_are_listed(self):
        self.write("T001-a.md", task_text("T001", "Chờ duyệt", "cho-duyet"))
        self.write(
            "T002-b.md",
            task_text(
                "T002",
                "Cần Giám đốc chốt",
                "inbox",
                criteria=[
                    "Máy chạy xong",
                    "Giám đốc chấm điểm",
                ],
            ),
        )
        self.write(
            "T003-c.md",
            task_text(
                "T003",
                "Chủ dự án quyết",
                "ready",
                criteria=["Chờ chủ dự án xác nhận"],
            ),
        )
        self.write(
            "T004-d.md",
            task_text(
                "T004",
                "Đã xong",
                "xong",
                criteria=["Giám đốc đã duyệt"],
            ),
        )
        self.write(
            "T005-e.md",
            task_text(
                "T005",
                "Đã tick",
                "inbox",
                criteria=["Giám đốc đã duyệt"],
            ).replace("- [ ] Giám đốc", "- [x] Giám đốc"),
        )
        self.write("T006-f.md", task_text("T006", "Bình thường", "inbox"))

        tasks = load_tasks(self.root)
        section = build_dev_progress_section(tasks)

        self.assertEqual(
            [item["id"] for item in section["waiting"]],
            ["T001", "T003", "T002"],
        )

    def test_no_waiting_tasks_is_an_empty_list(self):
        self.write("T001-a.md", task_text("T001", "Bình thường", "inbox"))

        section = build_dev_progress_section(load_tasks(self.root))

        self.assertEqual(section["waiting"], [])

    def test_waiting_list_is_capped_and_the_rest_counted(self):
        for index in range(1, 8):
            self.write(
                f"T{index:03d}-task.md",
                task_text(f"T{index:03d}", f"Chờ duyệt {index}", "cho-duyet"),
            )

        section = build_dev_progress_section(load_tasks(self.root))

        self.assertEqual(len(section["waiting"]), 5)
        self.assertEqual(section["waiting_remaining"], 2)


class SectionFromEnvironmentTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)

    def test_default_path_is_the_container_mount(self):
        self.assertEqual(DEFAULT_TASKS_DIR, "/app/tasks")

    def test_uses_the_configured_directory(self):
        tasks_dir = self.root / "tasks"
        tasks_dir.mkdir()
        (tasks_dir / "T001-a.md").write_text(
            task_text("T001", "Việc thật", "xong"), encoding="utf-8"
        )

        section = dev_progress_section_from_env({TASKS_DIR_ENV: str(tasks_dir)})

        self.assertTrue(section["available"])
        self.assertEqual(section["done"], 1)

    def test_missing_directory_returns_an_unavailable_section(self):
        section = dev_progress_section_from_env(
            {TASKS_DIR_ENV: str(self.root / "missing")}
        )

        self.assertEqual(section, {"available": False})


if __name__ == "__main__":
    unittest.main()
