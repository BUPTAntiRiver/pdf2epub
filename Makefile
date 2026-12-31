.PHONY: test test-ocr demo

test:
	python3 -m unittest discover -s tests -v

test-ocr:
	PDF2EPUB_TEST_OCR=1 python3 -m unittest tests.test_integration.IntegrationTests.test_ocr_scanned_page -v

demo:
	python3 examples/make_demo.py
	python3 -m pdf2epub examples/demo.pdf -o examples/demo.epub --overwrite --report examples/demo.report.json
