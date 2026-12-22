import unittest
from pathlib import Path
from unittest.mock import patch

from backend.skydive.doc_practical import (
    _extract_android_sources,
    _extract_custom_output_name,
    classify_practical,
    find_practical_document,
    read_document_text,
)


class TestDocPracticalEngine(unittest.TestCase):
    def test_classify_and_output_name(self):
        self.assertEqual(
            classify_practical("Microsoft Excel PivotTable Slicers Save as Sales_Dashboard.xlsx", Path("p2.docx")),
            "excel",
        )
        self.assertEqual(
            classify_practical("Android Studio activity_main.xml MainActivity.java setContentView", Path("p1.docx")),
            "android",
        )
        self.assertEqual(
            classify_practical("Write a binary search function in Python", Path("lab3.txt")),
            "python",
        )
        self.assertEqual(
            _extract_custom_output_name("run practical 2 and name the excel test skydive", ""),
            "test skydive.xlsx",
        )
        self.assertEqual(
            _extract_custom_output_name("run practical 2", "Step 7: Save the file as 'Sales_Dashboard.xlsx'."),
            "Sales_Dashboard.xlsx",
        )

    def test_extract_android_sources(self):
        sample = (
            'Intro text\n<?xml version="1.0" encoding="utf-8"?>\n'
            '<ScrollView xmlns:android="http://schemas.android.com/apk/res/android">\n'
            '<LinearLayout><TextView android:text="Inner"/></LinearLayout>\n'
            '<Button android:id="@+id/btnShare"/></ScrollView>\n'
            'File 2: MainActivity.java\n'
            'package com.example.demo;\n'
            'import android.app.Activity;\n'
            'public class MainActivity extends Activity { }\n'
            'Trailing notes here.'
        )
        pkg, xml_src, java_src = _extract_android_sources(sample)
        self.assertEqual(pkg, "com.example.demo")
        self.assertTrue(xml_src.startswith("<?xml"))
        self.assertTrue(xml_src.endswith("</ScrollView>"))
        self.assertIn("btnShare", xml_src)
        self.assertIn("public class MainActivity", java_src)
        self.assertNotIn("Trailing notes", java_src)


if __name__ == "__main__":
    unittest.main()
