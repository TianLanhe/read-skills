#!/usr/bin/env python3
"""Render a checked book summary as a self-contained reading page."""

import argparse
from html import escape
from itertools import groupby
import json
from pathlib import Path
import re
from string import Template


TEMPLATE = Path(__file__).resolve().parents[1] / 'assets' / 'summary.html'
DEPTHS = {
    '30s': ('30 秒', '30 seconds'),
    '3m': ('3 分钟', '3 minutes'),
    '10m': ('10 分钟', '10 minutes'),
}
LABELS = {
    'zh': ('实际覆盖', '缺少原文', '包含剧透', '阅读档位', '本档目录', '回看原文', '原文索引'),
    'en': ('Coverage', 'Source gaps', 'Contains spoilers', 'Reading length', 'Contents', 'Passages', 'Source note'),
}
CHAPTER_VIEWS = ('chapters', 'sections')
BOOK_LABELS = {'zh': '全书', 'en': 'Book'}
PARTIAL_LABELS = {'zh': '已读内容', 'en': 'Available text'}
CHAPTER_LABELS = {
    'zh': ('逐章 · 3 分钟', '逐小节 · 30 秒', '书籍目录', '部分正文', '缺正文', 'AI 划分', '上一章', '下一章', '本章小节'),
    'en': ('By chapter · 3 min', 'By section · 30 sec', 'Book contents', 'Partial text', 'Source missing', 'AI division', 'Previous chapter', 'Next chapter', 'Sections in this chapter'),
}
INLINE = re.compile(r'\*\*(.+?)\*\*|\\(\[[1-9][0-9]*\])|\[([1-9][0-9]*)\]')


def as_object(value, context):
    if not isinstance(value, dict):
        raise ValueError(f'{context} must be an object')
    return value


def as_list(value, context):
    if not isinstance(value, list):
        raise ValueError(f'{context} must be a list')
    return value


def as_text(value, context):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{context} must be non-empty text')
    return value


def format_inline(text, mode, source_count, literal_text, bold_text, source_ref):
    rendered = []
    start = 0
    for token in INLINE.finditer(text):
        rendered.append(literal_text(text[start:token.start()]))
        bold, literal, reference = token.groups()
        if bold is not None:
            rendered.append(bold_text(format_inline(bold, mode, source_count, literal_text, bold_text, source_ref)))
        elif literal is not None:
            rendered.append(literal_text(literal))
        else:
            number = int(reference)
            if number > source_count:
                raise ValueError(f'{mode}: [{number}] has no corresponding source')
            rendered.append(source_ref(number))
        start = token.end()
    rendered.append(literal_text(text[start:]))
    return ''.join(rendered)


def read_sources(sources, mode):
    for number, data in enumerate(sources, 1):
        context = f'{mode} source {number}'
        source = as_object(data, context)
        location = as_text(source.get('location'), f'{context} location')
        reason = as_text(source.get('reason'), f'{context} reason')
        excerpt = as_text(source['excerpt'], f'{context} excerpt') if 'excerpt' in source else ''
        yield number, location, reason, excerpt


def render_sources(sources, mode, label, heading='h3'):
    if not sources:
        return ''
    entries = []
    for number, location, reason, excerpt in read_sources(sources, mode):
        quotation = f'<blockquote>{escape(excerpt)}</blockquote>' if excerpt else ''
        entries.append(
            f'<details id="source-{mode}-{number}">'
            f'<summary><span class="source-number">[{number}]</span> {escape(location)}</summary>'
            f'<div class="source-body"><p>{escape(reason)}</p>{quotation}</div></details>'
        )
    return f'<section class="sources" aria-label="{label}"><{heading}>{label}</{heading}>{"".join(entries)}</section>'


def read_blocks(blocks, mode):
    has_heading = False
    for entry in blocks:
        block = as_object(entry, f'{mode} block')
        kind = block.get('kind')
        if kind == 'heading':
            level = block.get('level', 1)
            if type(level) is not int or level not in (1, 2):
                raise ValueError(f'{mode}: heading level must be 1 or 2')
            if level == 2 and not has_heading:
                raise ValueError(f'{mode}: the first heading must have level 1')
            has_heading = True
            yield kind, as_text(block.get('text'), f'{mode} heading'), level
        elif kind == 'paragraph':
            yield kind, as_text(block.get('text'), f'{mode} paragraph'), None
        elif kind == 'list':
            items = as_list(block.get('items'), f'{mode} list items')
            ordered = block.get('ordered', False)
            if not items or not isinstance(ordered, bool):
                raise ValueError(f'{mode}: a list needs items and a boolean ordered flag')
            yield kind, [as_text(item, f'{mode} list item') for item in items], ordered
        else:
            raise ValueError(f'{mode}: unknown block kind {kind!r}')


def render_blocks(blocks, mode, render_inline, contents_label=None, base_level=2):
    markup = []
    headings = []
    for kind, value, option in read_blocks(blocks, mode):
        if kind == 'heading':
            identifier = f'section-{mode}-{len(headings) + 1}'
            heading = escape(value)
            tag = f'h{option + base_level}'
            headings.append((identifier, heading, option))
            markup.append(f'<{tag} id="{identifier}">{heading}</{tag}>')
        elif kind == 'paragraph':
            markup.append(f'<p>{render_inline(value)}</p>')
        else:
            tag = 'ol' if option else 'ul'
            entries = ''.join(f'<li>{render_inline(item)}</li>' for item in value)
            markup.append(f'<{tag}>{entries}</{tag}>')

    contents = ''
    if contents_label and (len(headings) >= 3 or (mode == '10m' and len(headings) >= 2)):
        links = ''.join(
            f'<li class="toc-level-{level}"><a href="#{identifier}">{heading}</a></li>'
            for identifier, heading, level in headings
        )
        contents = f'<nav class="contents" aria-label="{contents_label}"><p>{contents_label}</p><ul>{links}</ul></nav>'
    return contents + ''.join(markup)


def read_summary(data, identifier):
    summary = as_object(data, f'{identifier} summary')
    return (
        as_text(summary.get('overview'), f'{identifier} overview'),
        as_list(summary.get('blocks', []), f'{identifier} blocks'),
        as_list(summary.get('sources', []), f'{identifier} sources'),
    )


def render_summary(data, identifier, language, base_level=2):
    overview, blocks, sources = read_summary(data, identifier)
    _, _, _, _, contents_label, sources_label, ref_label = LABELS[language]

    def source_ref(number):
        return (f'<a class="source-ref" href="#source-{identifier}-{number}" '
                f'aria-label="{ref_label} {number}">[{number}]</a>')

    def render_inline(text):
        return format_inline(text, identifier, len(sources), escape, lambda value: f'<strong>{value}</strong>', source_ref)

    blocks = render_blocks(blocks, identifier, render_inline, contents_label, base_level)
    index = render_sources(sources, identifier, sources_label, f'h{base_level + 1}')
    return f'<p class="overview">{render_inline(overview)}</p>{blocks}{index}'


def read_entry(data, number, context, section=False):
    entry = as_object(data, context)
    title = as_text(entry.get('title'), f'{context} title')
    status = entry.get('status', 'complete')
    if status not in ('complete', 'partial', 'missing'):
        raise ValueError(f'{context}: unknown status {status!r}')
    generated = entry.get('generated', False) if section else False
    if not isinstance(generated, bool) or (generated and status == 'missing'):
        raise ValueError(f'{context}: generated must be a boolean for an available section')
    if generated and len(title.strip()) > 10:
        raise ValueError(f'{context}: generated title must be at most 10 characters')
    scope = entry.get('scope', '')
    if 'scope' in entry or status == 'partial' or generated:
        scope = as_text(scope, f'{context} scope')
    if status == 'missing' and 'summary' in entry:
        raise ValueError(f'{context}: missing entries cannot carry summaries')
    return {
        'number': number, 'title': escape(title), 'status': status, 'generated': generated,
        'scope': escape(scope), 'summary': entry.get('summary'),
    }


def read_chapters(report, views):
    chapters = []
    for number, data in enumerate(as_list(report.get('chapters'), 'chapters'), 1):
        context = f'chapter {number}'
        chapter = read_entry(data, number, context)
        chapter['part'] = escape(as_text(data['part'], f'{context} part')) if 'part' in data else ''
        chapter['sections'] = [read_entry(section, index, f'{context} section {index}', section=True)
                               for index, section in enumerate(as_list(data.get('sections', []), f'{context} sections'), 1)]
        if chapter['status'] == 'missing':
            if any(s['status'] != 'missing' for s in chapter['sections']):
                raise ValueError(f'{context}: sections of a missing chapter must also be missing')
        else:
            if 'chapters' in views and chapter['summary'] is None:
                raise ValueError(f'{context}: a readable chapter needs its summary')
            if 'sections' in views and not any(s['status'] != 'missing' for s in chapter['sections']):
                raise ValueError(f'{context}: a readable chapter needs readable sections')
            if chapter['status'] == 'complete' and any(s['status'] != 'complete' for s in chapter['sections']):
                raise ValueError(f'{context}: incomplete sections require partial chapter coverage')
        chapters.append(chapter)
    if not any(chapter['status'] != 'missing' for chapter in chapters):
        raise ValueError('chapters must include readable content')
    return chapters


def chapter_link(target, title, attributes=''):
    return f'<a href="#{target}" data-reading-link{attributes}>{title}</a>'


def render_layered(chapters, views, language):
    chapter_label, section_label, directory, partial, missing, generated, previous, following, in_chapter = CHAPTER_LABELS[language]
    readable = [chapter for chapter in chapters if chapter['status'] != 'missing']

    def badge(entry):
        labels = []
        if entry['generated']:
            labels.append(generated)
        if entry['status'] != 'complete':
            labels.append(partial if entry['status'] == 'partial' else missing)
        return ''.join(f'<span class="entry-badge">{label}</span>' for label in labels)

    def scope_line(entry):
        return f'<p class="entry-scope">{LABELS[language][0]} · {entry["scope"]}</p>' if entry['scope'] else ''

    def section_link(section, chapter_number):
        title = section['title'] + badge(section)
        return (f'<span class="unavailable">{title}</span>' if section['status'] == 'missing'
                else chapter_link(f'sections-{chapter_number}-{section["number"]}', title))

    def scope_navigation(entries, mode):
        items = []
        for chapter in entries:
            number = chapter['number']
            title = chapter['title'] + badge(chapter)
            unavailable = chapter['status'] == 'missing'
            target = (f'<span class="unavailable">{title}</span>' if unavailable
                      else chapter_link(f'{mode}-{number}', title, f' data-chapter-link="{number}"'))
            children = ''
            if mode == 'sections' and chapter['sections']:
                links = ''.join(f'<li>{section_link(section, number)}</li>' for section in chapter['sections'])
                selection = '' if unavailable else f' data-child-chapter="{number}"'
                children = f'<ul class="toc-sections"{selection}>{links}</ul>'
            items.append(f'<li>{target}{children}</li>')
        return ''.join(items)

    sidebar = []
    articles = []
    for mode in CHAPTER_VIEWS:
        if mode not in views:
            continue
        label = chapter_label if mode == 'chapters' else section_label
        groups = []
        for part, entries in groupby(chapters, key=lambda chapter: chapter['part']):
            heading = f'<p class="part-title">{part}</p>' if part else ''
            groups.append(f'{heading}<ul>{scope_navigation(entries, mode)}</ul>')
        sidebar.append(f'<nav data-directory="{mode}" aria-label="{directory} · {label}">'
                       f'<p class="directory-title">{directory}</p>{"".join(groups)}</nav>')
        for index, chapter in enumerate(readable):
            number = chapter['number']
            identifier = f'{mode}-{number}'
            if mode == 'chapters':
                content = render_summary(chapter['summary'], identifier, language)
                if 'sections' in views:
                    links = ''.join(f'<li>{section_link(section, number)}</li>' for section in chapter['sections'])
                    content += f'<nav class="chapter-drill" aria-label="{in_chapter}"><h3>{in_chapter}</h3><ul>{links}</ul></nav>'
            else:
                sections = []
                for section in chapter['sections']:
                    if section['status'] == 'missing':
                        continue
                    section_id = f'{identifier}-{section["number"]}'
                    sections.append(f'<section class="reading-section" id="{section_id}" aria-labelledby="title-{section_id}">'
                                    f'<h3 id="title-{section_id}" tabindex="-1">{section["title"]}{badge(section)}</h3>'
                                    f'{scope_line(section)}{render_summary(section["summary"], section_id, language, 3)}</section>')
                content = ''.join(sections)
            previous_link = '' if index == 0 else chapter_link(f'{mode}-{readable[index - 1]["number"]}', previous, ' rel="prev"')
            next_link = '' if index == len(readable) - 1 else chapter_link(f'{mode}-{readable[index + 1]["number"]}', following, ' rel="next"')
            articles.append(f'<article class="chapter-article" id="{identifier}" data-mode="{mode}" data-chapter="{number}" '
                            f'aria-labelledby="title-{identifier}"><h2 id="title-{identifier}" tabindex="-1">'
                            f'{chapter["title"]}{badge(chapter)}</h2>{scope_line(chapter)}{content}'
                            f'<footer class="chapter-turn">{previous_link}{next_link}</footer></article>')
    return (f'<div class="chapter-layout"><aside aria-label="{directory}">{"".join(sidebar)}</aside>'
            f'<div class="chapter-content">{"".join(articles)}</div></div>')


def read_report(data):
    report = as_object(data, 'report')
    title = as_text(report.get('title'), 'title')
    scope = as_text(report.get('scope'), 'scope')
    language = as_text(report.get('lang', 'zh-CN'), 'lang')
    lang_key = 'zh' if language.lower().split('-')[0] == 'zh' else 'en'
    gaps = [as_text(gap, 'source gap') for gap in as_list(report.get('gaps', []), 'gaps')]
    spoiler = report.get('spoiler', False)
    if not isinstance(spoiler, bool):
        raise ValueError('spoiler must be a boolean')

    by_mode = {}
    for entry in as_list(report.get('summaries', []), 'summaries'):
        summary = as_object(entry, 'summary')
        mode = as_text(summary.get('mode'), 'mode')
        if mode not in DEPTHS or mode in by_mode:
            raise ValueError(f'unknown or duplicate mode: {mode}')
        by_mode[mode] = summary
    views = as_list(report.get('chapter_views', []), 'chapter_views')
    if any(views.count(view) > 1 or view not in CHAPTER_VIEWS for view in views):
        raise ValueError('chapter_views may list chapters and sections once each')
    if 'chapters' in report and not views:
        raise ValueError('chapters requires at least one chapter view')
    if not by_mode and not views:
        raise ValueError('summaries must contain at least one depth')

    chapters = read_chapters(report, views) if views else []
    whole_book = report.get('whole_book', False)
    if views and not isinstance(whole_book, bool):
        raise ValueError('whole_book must be a boolean')
    full_coverage = whole_book and not gaps and all(chapter['status'] == 'complete' for chapter in chapters)
    return {
        'title': title, 'scope': scope, 'language': language, 'lang_key': lang_key, 'gaps': gaps,
        'spoiler': spoiler, 'summaries': by_mode, 'views': views, 'chapters': chapters, 'full_coverage': full_coverage,
    }


def render_document(data):
    report = read_report(data)
    lang_key = report['lang_key']
    coverage, gap_label, spoiler_label, depth_label, *_ = LABELS[lang_key]
    gap_markup = ''.join(f'<li>{escape(gap)}</li>' for gap in report['gaps'])
    gaps_markup = f'<div class="gaps"><strong>{gap_label}</strong><ul>{gap_markup}</ul></div>' if gap_markup else ''
    spoiler_markup = f'<p class="spoiler">{spoiler_label}</p>' if report['spoiler'] else ''
    by_mode, views, chapters = report['summaries'], report['views'], report['chapters']
    full_coverage = report['full_coverage']
    overview_label = (BOOK_LABELS if full_coverage else PARTIAL_LABELS)[lang_key]
    modes = [mode for mode in DEPTHS if mode in by_mode] + [mode for mode in CHAPTER_VIEWS if mode in views]
    default = '3m' if '3m' in by_mode else modes[0]
    articles = []
    choices = []
    for mode, labels in DEPTHS.items():
        if mode not in by_mode:
            continue
        summary = by_mode[mode]
        depth = labels[0 if lang_key == 'zh' else 1]
        label = f'{overview_label} {depth}' if views else depth
        articles.append(
            f'<article id="summary-{mode}" data-mode="{mode}" aria-labelledby="depth-title-{mode}">'
            f'<h2 class="mode-title" id="depth-title-{mode}">{label}</h2>'
            f'{render_summary(summary, mode, lang_key)}</article>'
        )
        choices.append((mode, label))
    choices += [(mode, label) for mode, label in zip(CHAPTER_VIEWS, CHAPTER_LABELS[lang_key][:2]) if mode in views]
    controls = []
    for mode, label in choices:
        checked = ' checked' if mode == default else ''
        controls.append(f'<label><input type="radio" name="depth" value="{mode}"{checked}><span>{label}</span></label>')

    chooser = ''
    if len(controls) > 1:
        chooser = f'<fieldset class="depth" hidden><legend>{depth_label}</legend>{"".join(controls)}</fieldset>'
    return Template(TEMPLATE.read_text(encoding='utf-8')).substitute(
        language=escape(report['language']), title=escape(report['title']), coverage=coverage,
        scope=escape(report['scope']), gaps=gaps_markup,
        spoiler=spoiler_markup, chooser=chooser, articles=''.join(articles), default=default,
        layered=render_layered(chapters, views, lang_key) if views else '',
    )


def run_export(extension, render, description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('summary', type=Path, help='UTF-8 JSON containing the checked summary')
    parser.add_argument('--output', type=Path, required=True, help=f'path to a new {extension} file')
    args = parser.parse_args()
    if args.output.suffix.lower() != f'.{extension}':
        parser.error(f'--output must have a .{extension} extension')

    try:
        data = json.loads(args.summary.read_text(encoding='utf-8'))
        document = render(data)
        content = document.encode('utf-8') if isinstance(document, str) else document
        with args.output.open('xb') as output:
            output.write(content)
    except FileExistsError:
        parser.exit(2, f'Output already exists: {args.output}\n')
    except (OSError, ValueError) as error:
        parser.exit(2, f'Unable to render summary: {error}\n')
    print(args.output.resolve())


if __name__ == '__main__':
    run_export('html', render_document, __doc__)
