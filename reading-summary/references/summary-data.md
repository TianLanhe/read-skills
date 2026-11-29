# 结构化定稿

完成选定范围的梗概与引用复核后，保存一份 UTF-8 JSON 到当前任务工作区。后续换格式时读取该文件。用户指定已有稿中的某档或某章时，可另取相应字段用于本次渲染，完整定稿留供复用。若该次定稿不可访问，请用户提供定稿。用户要求补档时，保留已有段落和索引，直接添加补写的档位。

## 对话交付

用 Skill 目录下的脚本生成 Markdown。读出并原样呈现在对话中，保留标题、段落、编号及对应出处。输出使用工作区中可写的新路径。

```bash
python3 scripts/render_markdown.py SUMMARY.json --output SUMMARY.md
```

## 数据结构

下面以一段简短的实用书内容演示数据形态。实际使用时用核对过的正文替换字段。

```json
{
  "title": "街区树荫",
  "scope": "第 2 章 › 午后的路",
  "scope_title": "第 2 章 午后的路",
  "gaps": ["第 3 节只有目录"],
  "lang": "zh-CN",
  "summaries": [
    {
      "mode": "3m",
      "overview": "本章把正午路线与沿街遮阴联系起来。较高遮阴率与较少绕行的关联**只在晴天观察到**。[1]",
      "blocks": [
        {"kind": "heading", "text": "比较同宽的两条街道"},
        {"kind": "paragraph", "text": "研究者比较两条同宽街道的树冠覆盖，并记录正午的步行路线。"}
      ],
      "sources": [
        {"location": "第 2 章 › 午后的路，L13", "reason": "说明天气条件会影响结论。", "excerpt": "较高的遮阴率只在晴天与较少的绕行相关。"}
      ]
    }
  ]
}
```

- `title` 和 `scope` 必填。`title` 用书名，`scope` 写实际覆盖范围。指定章、节或选段时，用 `scope_title` 提供适合电子书书架显示的简短范围名。`gaps` 可省略，无缺失时也可传 `[]`。`spoiler: true` 在页首加剧透提示。`lang` 默认为 `zh-CN`，非中文时可使用 `en` 或其他语言标签，界面控件使用英文。
- `summaries` 列总体视图，分别用 `30s`、`3m`、`10m`，每档最多一次。每档必填 `overview`。有 `3m` 时首次打开优先展示它。只交付逐章或逐小节视图时可以省略 `summaries`。
- `blocks` 可省略。段落用 `{"kind":"paragraph","text":"…"}`。小标题用 `{"kind":"heading","text":"…"}`。需要在小标题下再分一层时加 `"level":2`，上一级用默认的 `1`。列表用 `{"kind":"list","ordered":true,"items":["…"]}`，并列项可省略 `ordered`。各段及条目可用 `**文字**` 加粗。原始 HTML 按普通文字呈现。
- `sources` 是该档的原文索引，按本档首次引用的顺序排列。用 `[1]`、`[2]` 在相关段落或条目引用同档对应项。每项写 `location`（准确出处）和 `reason`（这段内容为何值得回看）。`excerpt` 用已核对的少量原句。适合转述的段落可省略 `excerpt`，在 `reason` 写明关键内容和作用。`overview`、`blocks` 和 `sources` 已能满足格式，避免引入整本原文、远程资源或附件。
- 正文里出现书中的原有编号（如 `[1]`）时，在 JSON 字符串中写成 `\\[1]`，各格式保留原编号。`excerpt` 是原文，直接写原样即可。

## 逐章与逐小节数据

有分层视图时，再加下列两个字段。单范围 JSON 沿用上面的格式。

```json
{
  "chapter_views": ["chapters", "sections"],
  "chapters": [
    {
      "part": "上篇 城市的路",
      "title": "第 1 章 观察街道",
      "status": "partial",
      "scope": "第 1 节正文及章首，L5–24",
      "summary": {"overview": "本章已读部分交代了街道比较的观察方法。"},
      "sections": [
        {
          "title": "选择街道",
          "generated": true,
          "scope": "章首，L5–10",
          "summary": {"overview": "作者先解释如何选择宽度相同的街道。"}
        },
        {
          "title": "1．正午的路线",
          "summary": {"overview": "记录正午的步行路线，比较行人有没有绕开暴晒路段。[1]", "sources": [{"location": "第 1 章 › 正午的路线，L13", "reason": "说明观察条件。"}]}
        },
        {"title": "2．夜间的路线", "status": "missing"}
      ]
    },
    {
      "title": "第 2 章 回到现场",
      "status": "missing",
      "sections": [{"title": "1．再次测量", "status": "missing"}]
    }
  ]
}
```

- `chapter_views` 用 `chapters`（每章 3 分钟）、`sections`（每节 30 秒），或两项一起。整书默认五视图时同时提供 `summaries` 的三档。确认范围覆盖全书正文后才写 `whole_book: true`，三档总览显示为「全书」。其余分层交付用「已读内容」。只交付单个分层视图时，只准备该视图所需的摘要。
- `chapters` 和各章的 `sections` 依原文顺序填写。相邻章节使用同一个 `part` 表示同一部／篇。`title` 沿用原题。AI 节加 `generated: true`，标题最多 10 字，并提供 `scope` 指向原文连续范围。
- `status` 默认 `complete`。`partial` 必须提供实际 `scope`。`missing` 保留标题、可选 `part` 和状态，页面显示为缺正文。缺正文的章可在 `sections` 保留从目录确认的小节，并把它们都标为 `missing`。可读的章在逐章视图必须有 `summary`。在逐小节视图必须有至少一个可读小节，每个可读小节必须有自己的 `summary`。
- 章与节的 `summary` 使用 `overview`、`blocks` 和 `sources`，时长由视图确定。编号只在所属章或节内有效，各自从 `[1]` 开始，索引可用短摘或可查的转述位置。

## 交付前核对

逐条检查编号所属范围、准确出处和短摘。多格式交付时，按同一档位和范围比对正文、标题、次序、索引条目及编号对应关系。定稿 JSON 留在任务工作区供复用。
