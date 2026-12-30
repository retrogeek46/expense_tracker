"""File type from content, not extension: many Indian bank '.xls' exports are HTML or tab-separated text."""


class IngestError(Exception):
    """A problem the user can act on; the message is shown as is."""


def detect(data: bytes) -> str:
    head = data[:4096].lstrip(b"\xef\xbb\xbf \r\n\t")
    if not data.strip():
        raise IngestError("The file is empty.")
    if b"%PDF-" in data[:1024]:
        return "pdf"
    if data.startswith(b"PK\x03\x04"):
        return "xlsx"
    if data.startswith(b"\xd0\xcf\x11\xe0"):
        if "EncryptedPackage".encode("utf-16-le") in data:
            raise IngestError("This Excel file is password protected. Save a copy without the password and upload that.")
        return "xls"
    low = head.lower()
    if low.startswith((b"<html", b"<!doctype html", b"<table", b"<?xml", b"<meta", b"<head", b"<style")) or b"<table" in low:
        return "html"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" not in head:
        return "csv"
    raise IngestError("Unsupported file type. Upload a PDF, Excel or CSV statement.")
