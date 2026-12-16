"""English (and Chinese weekday) date input, next to the original Chinese forms."""

from __future__ import annotations

import unittest
from datetime import date

from _plugin_loader import load_plugin_module

PACKAGE = "course_schedule_english_dates_test_plugin"
day_off = load_plugin_module(PACKAGE, "day_off")
time_range = load_plugin_module(PACKAGE, "time_range")
errors = load_plugin_module(PACKAGE, "errors")

TODAY = date(2026, 9, 16)  # a Wednesday


def one(text: str, today: date = TODAY):
    return day_off.single_day_query(text, today)


class EnglishDayTests(unittest.TestCase):
    def test_relative_words(self) -> None:
        self.assertEqual(one("today"), date(2026, 9, 16))
        self.assertEqual(one("Tomorrow"), date(2026, 9, 17))
        self.assertEqual(one("yesterday"), date(2026, 9, 15))
        self.assertEqual(one("the day after tomorrow"), date(2026, 9, 18))
        self.assertEqual(one("day before yesterday"), date(2026, 9, 14))
        self.assertEqual(one("tmr"), date(2026, 9, 17))

    def test_month_names_in_either_order_with_or_without_year(self) -> None:
        for text in ("Sep 17", "sept 17", "September 17", "Sep 17th", "17 Sep", "17th of September", "Sep. 17"):
            self.assertEqual(one(text), date(2026, 9, 17), text)
        for text in ("Sep 17 2027", "Sep 17, 2027", "17 September 2027", "September 17th, 2027"):
            self.assertEqual(one(text), date(2027, 9, 17), text)

    def test_numeric_forms(self) -> None:
        for text in ("9/17", "9.17", "9-17", "2026-09-17", "2026/9/17", "9月17日", "2026年9月17日"):
            self.assertEqual(one(text), date(2026, 9, 17), text)

    def test_weekdays_in_both_languages(self) -> None:
        # Bare: the next one on or after today.
        self.assertEqual(one("wednesday"), date(2026, 9, 16))
        self.assertEqual(one("Mon"), date(2026, 9, 21))
        self.assertEqual(one("周一"), date(2026, 9, 21))
        self.assertEqual(one("星期三"), date(2026, 9, 16))
        # this / next / last week.
        self.assertEqual(one("this monday"), date(2026, 9, 14))
        self.assertEqual(one("本周一"), date(2026, 9, 14))
        self.assertEqual(one("next friday"), date(2026, 9, 25))
        self.assertEqual(one("下周五"), date(2026, 9, 25))
        self.assertEqual(one("下下周一"), date(2026, 9, 28))
        self.assertEqual(one("last sunday"), date(2026, 9, 13))
        self.assertEqual(one("上周日"), date(2026, 9, 13))
        self.assertEqual(one("coming tue"), date(2026, 9, 22))

    def test_impossible_and_unknown(self) -> None:
        with self.assertRaises(errors.UserError) as caught:
            one("Feb 30")
        self.assertEqual(caught.exception.key, "date.invalid")
        with self.assertRaises(errors.UserError) as caught:
            one("someday")
        self.assertEqual(caught.exception.key, "date.unrecognized")
        with self.assertRaises(errors.UserError) as caught:
            one("Sep 17 to Sep 19")
        self.assertEqual(caught.exception.key, "date.oneDayOnly")
        self.assertEqual(caught.exception.params["count"], 3)

    def test_marker_arguments_split_dates_from_members(self) -> None:
        days, rest = day_off.split_day_override_args("Oct 1 to Oct 8 for Alice", TODAY)
        self.assertEqual((len(days), days[0], days[-1], rest), (8, date(2026, 10, 1), date(2026, 10, 8), ["Alice"]))
        days, rest = day_off.split_day_override_args("tomorrow @Sun", TODAY)
        self.assertEqual((days, rest), ([date(2026, 9, 17)], ["Sun"]))
        days, rest = day_off.split_day_override_args("next monday Bob Smith", TODAY)
        self.assertEqual((days, rest), ([date(2026, 9, 21)], ["Bob", "Smith"]))
        # A make-up day reads "to" as glue: a target day and a source day.
        days, rest = day_off.split_day_override_args("Oct 11 to Oct 8", TODAY, ranges=False)
        self.assertEqual((days, rest), ([date(2026, 10, 11), date(2026, 10, 8)], []))
        days, _rest = day_off.split_day_override_args("Oct 11 uses Oct 8", TODAY, ranges=False)
        self.assertEqual(days, [date(2026, 10, 11), date(2026, 10, 8)])

    def test_chinese_text_is_left_alone_by_the_english_pass(self) -> None:
        for text in ("10月1日至10月8日 小明", "上官婉儿", "明天的课"):
            self.assertEqual(day_off.normalize_date_phrases(text), text)


class EnglishRangeTests(unittest.TestCase):
    def label(self, text: str) -> str:
        return time_range._parse_time_range(text, TODAY)[2]

    def test_week_and_month_words(self) -> None:
        self.assertEqual(self.label("this week"), "2026-09-14..2026-09-20")
        self.assertEqual(self.label("next week"), "2026-09-21..2026-09-27")
        self.assertEqual(self.label("Last Week"), "2026-09-07..2026-09-13")
        self.assertEqual(self.label("this month"), "2026-09-01..2026-09-30")
        self.assertEqual(self.label("last month"), "2026-08-01..2026-08-31")
        self.assertEqual(self.label("本周"), "2026-09-14..2026-09-20")

    def test_dates_and_ranges_in_any_form(self) -> None:
        self.assertEqual(self.label("Sep 17"), "2026-09-17")
        self.assertEqual(self.label("9.17"), "2026-09-17")
        self.assertEqual(self.label("next monday"), "2026-09-21")
        self.assertEqual(self.label("Sep 1 to Sep 30"), "2026-09-01..2026-09-30")
        self.assertEqual(self.label("Sep 1 through Sep 30"), "2026-09-01..2026-09-30")
        self.assertEqual(self.label("2026-09-01 - 2026-09-30"), "2026-09-01..2026-09-30")
        self.assertEqual(self.label("9月1日至9月30日"), "2026-09-01..2026-09-30")

    def test_errors_are_catalog_keys(self) -> None:
        with self.assertRaises(errors.UserError) as caught:
            time_range._parse_time_range("whenever", TODAY)
        self.assertEqual(caught.exception.key, "range.invalid")
        with self.assertRaises(errors.UserError) as caught:
            time_range._parse_time_range("2026-09-30 to 2026-09-01", TODAY)
        self.assertEqual(caught.exception.key, "range.reversed")

    def test_a_yearless_end_follows_its_start(self) -> None:
        # Each end used to pick its own nearest year, so these came out reversed.
        self.assertEqual(time_range._parse_time_range("9/1..1/15", date(2026, 7, 10))[2], "2026-09-01..2027-01-15")
        self.assertEqual(time_range._parse_time_range("3/1..6/30", date(2026, 12, 16))[2], "2027-03-01..2027-06-30")
        self.assertEqual(time_range._parse_time_range("Mar 1 to Jun 30", date(2026, 12, 16))[2], "2027-03-01..2027-06-30")
        self.assertEqual(time_range._parse_time_range("12/20..1/5", date(2026, 12, 16))[2], "2026-12-20..2027-01-05")


if __name__ == "__main__":
    unittest.main()
