from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from app.config import settings
from app.db import init_db, now, transaction
from app.main import extract_document
from app.documents import DocumentType, file_sha256
from app.services import daily_report, run_imports, score_all, seed


def add_document(source: Path, label: str, category: str, document_type: str) -> None:
    if source.suffix.lower() not in {".pdf", ".docx"}: raise ValueError("Only PDF and DOCX are supported")
    settings.upload_dir.mkdir(parents=True, exist_ok=True); target=settings.upload_dir/source.name
    shutil.copy2(source,target); mime="application/pdf" if source.suffix.lower()==".pdf" else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    typed = DocumentType(document_type)
    with transaction() as db: db.execute("INSERT OR IGNORE INTO documents(label,category,original_name,stored_path,mime_type,extracted_text,document_type,file_hash,created_at) VALUES(?,?,?,?,?,?,?,?,?)",(label,category,source.name,str(target),mime,extract_document(target,mime),typed.value,file_sha256(target),now()))


def main() -> None:
    parser=argparse.ArgumentParser(); sub=parser.add_subparsers(dest="command",required=True)
    sub.add_parser("init"); sub.add_parser("seed"); imp=sub.add_parser("import"); imp.add_argument("--sample-only",action="store_true"); sub.add_parser("score"); sub.add_parser("report")
    doc=sub.add_parser("add-document"); doc.add_argument("path",type=Path); doc.add_argument("--label",required=True); doc.add_argument("--category",required=True); doc.add_argument("--type",choices=[item.value for item in DocumentType],required=True)
    args=parser.parse_args(); init_db()
    if args.command=="seed": seed()
    elif args.command=="import": print(run_imports(not args.sample_only)); score_all()
    elif args.command=="score": print(f"Scored {score_all()} jobs")
    elif args.command=="report": print(daily_report())
    elif args.command=="add-document": add_document(args.path,args.label,args.category,args.type)
    else: print(f"Initialized {settings.database_path}")


if __name__ == "__main__": main()
