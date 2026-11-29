#!/usr/bin/env python3
"""Package a checked book summary as a reflowable EPUB."""

from collections import defaultdict
from datetime import datetime, timezone
from html import escape
from io import BytesIO
from itertools import groupby
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from render_summary import (
    CHAPTER_LABELS, DEPTHS, LABELS, as_text, format_inline, read_report,
    read_sources, read_summary, render_blocks, run_export,
)


XML = '<?xml version="1.0" encoding="UTF-8"?>\n'
CONTAINER = XML + (
    '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    '<rootfiles><rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/>'
    '</rootfiles></container>'
)
STYLESHEET = """
body { line-height: 1.6; }
h1, h2, h3, h4 { line-height: 1.35; break-after: avoid-page; }
.sources { margin-top: 1.3em; }
.source-entry { margin-bottom: 0.9em; }
.source-entry blockquote { margin: 0.4em 0 0.4em 1em; white-space: pre-wrap; }
.source-entry p { margin: 0.4em 0; }
.coverage { margin: 0.6em 0; }
a { text-decoration: underline; }
"""


def xhtml(title, body, language):
    lang = escape(language)
    return (
        f'{XML}<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
        f'xml:lang="{lang}" lang="{lang}"><head><title>{title}</title>'
        f'<link rel="stylesheet" type="text/css" href="reading.css"/></head><body>{body}</body></html>'
    )


def render_passage(data, identifier, lang_key, heading_level):
    overview, blocks, sources = read_summary(data, identifier)
    return_label = '返回正文' if lang_key == 'zh' else 'Back to text'
    references = defaultdict(list)

    def source_ref(number):
        anchor = f'ref-{identifier}-{number}-{len(references[number]) + 1}'
        references[number].append(anchor)
        return f'<a id="{anchor}" href="#source-{identifier}-{number}">[{number}]</a>'

    def inline(text):
        return format_inline(text, identifier, len(sources), escape, lambda value: f'<strong>{value}</strong>', source_ref)

    content = f'<p class="overview">{inline(overview)}</p>'
    content += render_blocks(blocks, identifier, inline, base_level=heading_level)
    if not sources:
        return content

    entries = []
    for number, location, reason, excerpt in read_sources(sources, identifier):
        targets = references[number]
        back = ' '.join(
            f'<a href="#{target}">{return_label}{f" {index}" if len(targets) > 1 else ""}</a>'
            for index, target in enumerate(targets, 1)
        )
        returns = f'<p>{back}</p>' if back else ''
        quotation = f'<blockquote>{escape(excerpt)}</blockquote>' if excerpt else ''
        entries.append(
            f'<div class="source-entry" id="source-{identifier}-{number}">'
            f'<p>[{number}] {escape(location)}</p><p>{escape(reason)}</p>{quotation}{returns}</div>'
        )
    heading = f'h{heading_level + 1}'
    label = LABELS[lang_key][5]
    return f'{content}<section class="sources"><{heading}>{label}</{heading}>{"".join(entries)}</section>'


def nav_list(nodes):
    entries = []
    for title, target, children in nodes:
        child_list = nav_list(children) if children else ''
        entries.append(f'<li><a href="{target}">{title}</a>{child_list}</li>')
    return f'<ol>{"".join(entries)}</ol>'


def group_entry(title, children):
    return title, children[0][1], children


def entry_title(entry, lang_key):
    _, _, _, partial, missing, generated, *_ = CHAPTER_LABELS[lang_key]
    labels = [entry['title']]
    if entry['generated']:
        labels.append(generated)
    if entry['status'] != 'complete':
        labels.append(missing if entry['status'] == 'missing' else partial)
    return ' · '.join(labels)


def scope_line(scope, language):
    return f'<p class="coverage">{LABELS[language][0]} · {scope}</p>' if scope else ''


def layered_pages(report, pages, auxiliary):
    lang_key = report['lang_key']
    chapter_label, section_label, _, _, _, _, _, _, drill_label = CHAPTER_LABELS[lang_key]
    views = report['views']
    directories = []

    for mode in ('chapters', 'sections'):
        if mode not in views:
            continue
        groups = []
        for part, chapters in groupby(report['chapters'], key=lambda entry: entry['part']):
            entries = []
            for chapter in chapters:
                number = chapter['number']
                title = entry_title(chapter, lang_key)
                identifier = f'{mode}-{number}'
                target = f'{identifier}.xhtml'
                children = []
                body = f'<h1>{title}</h1>{scope_line(chapter["scope"], lang_key)}'
                if mode == 'sections':
                    for section in chapter['sections']:
                        section_id = f'sections-{number}-{section["number"]}'
                        section_title = entry_title(section, lang_key)
                        children.append((section_title, f'{target}#{section_id}', []))
                        passage = ''
                        if section['status'] != 'missing':
                            passage = render_passage(section['summary'], section_id, lang_key, 2)
                        body += (
                            f'<section id="{section_id}"><h2>{section_title}</h2>'
                            f'{scope_line(section["scope"], lang_key)}{passage}</section>'
                        )
                if chapter['status'] == 'missing':
                    auxiliary.add(identifier)
                elif mode == 'chapters':
                    body += render_passage(chapter['summary'], identifier, lang_key, 1)
                    if 'sections' in views:
                        body += f'<p><a href="sections-{number}.xhtml">{drill_label}</a></p>'
                pages[identifier] = title, body
                entries.append((title, target, children))
            groups.extend([group_entry(part, entries)] if part else entries)
        label = chapter_label if mode == 'chapters' else section_label
        directories.append(group_entry(label, groups))
    return directories


def package_document(title, language, pages, auxiliary):
    identifier = f'urn:uuid:{uuid4()}'
    timestamp = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    manifest = ''.join(
        f'<item id="{page}" href="{page}.xhtml" media-type="application/xhtml+xml"/>' for page in pages
    )
    spine = ''.join(
        f'<itemref idref="{page}"' + (' linear="no"/>' if page in auxiliary else '/>') for page in pages
    )
    return (
        f'{XML}<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book-id">'
        f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="book-id">{identifier}</dc:identifier>'
        f'<dc:title>{title}</dc:title><dc:language>{escape(language)}</dc:language>'
        f'<meta property="dcterms:modified">{timestamp}</meta></metadata>'
        '<manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
        '<item id="reading-css" href="reading.css" media-type="text/css"/>'
        f'{manifest}</manifest><spine>{spine}</spine></package>'
    )


def coverage_markup(report):
    lang_key = report['lang_key']
    _, gap_label, spoiler_label, *_ = LABELS[lang_key]
    markup = scope_line(escape(report['scope']), lang_key)
    if report['gaps']:
        gaps = ''.join(f'<li>{escape(gap)}</li>' for gap in report['gaps'])
        markup += f'<p>{gap_label}</p><ul>{gaps}</ul>'
    if report['spoiler']:
        markup += f'<p>{spoiler_label}</p>'
    return markup


def render_epub(data):
    report = read_report(data)
    lang_key, language = report['lang_key'], report['language']
    chinese = lang_key == 'zh'
    scope_title = as_text(data['scope_title'], 'scope_title') if 'scope_title' in data else ''
    title = report['title']
    if chinese:
        title += f' · {scope_title}梗概'
    else:
        title += f' · Summary ({scope_title})' if scope_title else ' · Summary'
    title = escape(title)

    pages = {}
    auxiliary = set()
    overviews = []
    for mode in ('3m', '30s', '10m'):
        if mode not in report['summaries']:
            continue
        labels = DEPTHS[mode]
        section_title = labels[0 if chinese else 1]
        passage = render_passage(report['summaries'][mode], mode, lang_key, 1)
        identifier = f'summary-{mode}'
        pages[identifier] = section_title, f'<h1>{section_title}</h1>{passage}'
        overviews.append((section_title, f'{identifier}.xhtml', []))
    if '3m' in report['summaries'] and '30s' in report['summaries']:
        auxiliary.add('summary-30s')
    directories = layered_pages(report, pages, auxiliary)

    if overviews:
        if report['full_coverage']:
            heading = '全书梗概' if chinese else 'Book summary'
        else:
            heading = '已读内容梗概' if chinese else 'Summary of available text'
        directories.insert(0, group_entry(heading, overviews))

    first = next(page for page in pages if page not in auxiliary)
    first_title, first_body = pages[first]
    pages[first] = first_title, f'<p>{title}</p>{coverage_markup(report)}{first_body}'
    toc_label = CHAPTER_LABELS[lang_key][2]
    nav = xhtml(toc_label, f'<nav epub:type="toc" id="toc"><h1>{toc_label}</h1>{nav_list(directories)}</nav>', language)
    members = {
        'META-INF/container.xml': CONTAINER,
        'EPUB/package.opf': package_document(title, language, pages, auxiliary),
        'EPUB/nav.xhtml': nav,
        'EPUB/reading.css': STYLESHEET,
    }
    members.update({f'EPUB/{page}.xhtml': xhtml(label, content, language) for page, (label, content) in pages.items()})
    archive = BytesIO()
    with ZipFile(archive, 'w', compression=ZIP_DEFLATED) as book:
        book.writestr('mimetype', 'application/epub+zip', compress_type=ZIP_STORED)
        for name, content in members.items():
            if not name.endswith('.css'):
                try:
                    ElementTree.fromstring(content)
                except ElementTree.ParseError as error:
                    raise ValueError(f'{name}: {error}') from error
            book.writestr(name, content)
    return archive.getvalue()


if __name__ == '__main__':
    run_export('epub', render_epub, __doc__)
