"""Export the maintained V1.3 Markdown to Word with local diagrams.

Optional authoring tools: markdown-it-py, Playwright Chromium, LibreOffice.
These are not required to run ViVideo. Run the browser acceptance first to
produce /tmp/vivideo-design-v1.3.png using isolated fixture data.
"""
import asyncio
from html import escape
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile
from xml.etree import ElementTree as ET
from urllib.parse import unquote, urlsplit


HERE=Path(__file__).resolve().parent
DOCS=HERE.parent
FIGURES=HERE/'figures'/'v1.3'
TITLE='对话式视频推荐系统设计说明书-V1.3'


def diagram(name,title,boxes,edges,height=630):
    parts=[f'''<svg xmlns="http://www.w3.org/2000/svg" width="1500" height="{height}" viewBox="0 0 1500 {height}">
    <defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8" fill="#426358"/></marker></defs>
    <rect width="1500" height="{height}" fill="#fbfdfc"/>
    <style>text{{font-family:'Noto Sans CJK SC','Microsoft YaHei',sans-serif;fill:#233e33}}.label{{font-size:17px;fill:#527064}}</style>
    <text x="40" y="45" font-size="27" font-weight="600">{escape(title)}</text>''']
    for points,label,lx,ly in edges:
        parts.append(f'<polyline points="{points}" fill="none" stroke="#426358" stroke-width="2" marker-end="url(#arrow)"/>')
        parts.append(f'<text class="label" x="{lx}" y="{ly}">{escape(label)}</text>')
    for x,y,w,h,label,sub in boxes:
        parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="#edf5f0" stroke="#769e8d" stroke-width="2"/>')
        parts.append(f'<text x="{x+w/2}" y="{y+35}" text-anchor="middle" font-size="22">{escape(label)}</text>')
        for index,line in enumerate(sub.split('\n')):
            parts.append(f'<text x="{x+w/2}" y="{y+65+index*23}" text-anchor="middle" font-size="16">{escape(line)}</text>')
    parts.append('</svg>')
    path=FIGURES/(name+'.svg');path.write_text('\n'.join(parts))
    return path


def make_diagrams():
    return [diagram('architecture','图 2-1　实际进程、依赖与共享数据目录',[
        (40,240,210,100,'浏览器','React / CSS'),
        (350,240,240,100,'FastAPI 网关','JSON · SSE · Range/HEAD'),
        (710,90,270,100,'ZMQ 对话 Worker','ModelGateway · 工具编排'),
        (1120,90,260,100,'每回合 MCP 子进程','作用域固定 · 工具暂存'),
        (1120,255,260,100,'外部模型 API','可配置 Chat Completions'),
        (710,470,270,100,'下载 Worker','搜索 · yt-dlp · FFmpeg'),
        (350,470,240,100,'SQLite 数据','全局配置 / 独立空间库'),
        (1120,470,260,100,'本地媒体','MP4 · 封面 · VTT')],[
        ('250,285 350,285','HTTP',280,270),
        ('590,270 650,270 650,140 710,140','ZMQ',600,210),
        ('980,140 1120,140','stdio',1020,125),
        ('980,170 1050,170 1050,305 1120,305','HTTPS',995,235),
        ('470,340 470,470','短事务',480,420),
        ('845,190 845,405 550,405 550,470','读取 / 提交',675,430),
        ('590,520 710,520','持久任务',605,505),
        ('980,520 1120,520','校验后发布',995,505),
        ('1250,470 1250,385 585,385 585,340','网关读取媒体',1010,375)
    ]),diagram('turn-flow','图 4-1　模型等待与原子提交的边界',[
        (50,100,340,105,'1. 提交与校验','request_id · 原文 · 条件版本'),
        (570,100,340,105,'2. 领取处理权','generation · 同会话互斥'),
        (1090,100,350,105,'3. 模型 / MCP','查询候选 · 暂存条件与选择'),
        (1090,310,350,105,'4. 结果验证','已知 ID · 时长/排除 · 数量'),
        (570,310,340,105,'5. 短事务提交','核对代次 · 条件/消息/依据'),
        (50,310,340,105,'6. 回复与后续准备','文字 / ready 卡片 · SSE 补充'),
        (570,465,340,65,'失败或迟到','回滚或拒绝，保留原结果')],[
        ('390,150 570,150','短事务',425,135),
        ('910,150 1090,150','事务外等待',945,135),
        ('1265,205 1265,310','不持有写事务',1280,260),
        ('1090,360 910,360','有效结果',955,345),
        ('570,360 390,360','提交后可见',420,345),
        ('740,415 740,465','',765,450)
    ],height=540),diagram('data-model','图 5-1　每空间核心数据关系（含逻辑引用，完整表见正文）',[
        (40,105,270,105,'sessions','会话 · 摘要 · 删除标记'),
        (420,105,270,105,'messages','原文 / 回复 / 协议'),
        (800,105,270,105,'videos','规范来源 ID 与 URL'),
        (1180,105,270,105,'media_assets','缓存状态与附件事实'),
        (40,330,270,105,'session_needs','当前条件与版本'),
        (420,330,270,105,'need_revisions','按会话保存条件修订'),
        (800,330,270,105,'video_feedback','空间当前反馈 / 事件'),
        (40,555,270,105,'requests','请求状态与结果'),
        (420,555,270,105,'request_attempts','generation / 条件版本'),
        (800,555,270,105,'recommendation_evidence','条件 / 背景 / 候选观察'),
        (1180,555,270,105,'recommendation_items','顺序与冻结事实')],[
        ('310,155 420,155','1:N',345,140),
        ('1070,155 1180,155','1:0..1',1090,140),
        ('175,210 175,330','1:0..1',190,280),
        ('310,380 420,380','历史',345,365),
        ('935,210 935,330','1:0..1',950,280),
        ('175,435 175,555','会话请求',190,510),
        ('310,605 420,605','1:1',345,590),
        ('690,605 800,605','请求依据',705,590),
        ('1070,605 1180,605','1:N',1105,590),
        ('1070,180 1130,180 1130,500 1315,500 1315,555','引用视频',1150,485)
    ],height=715)]


async def rasterize(paths):
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(headless=True)
        page=await browser.new_page(device_scale_factor=1)
        for path in paths:
            await page.goto(path.as_uri())
            await page.locator('svg').screenshot(path=str(path.with_suffix('.png')))
        await browser.close()


def finish_document(path):
    w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    r='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    rel='http://schemas.openxmlformats.org/package/2006/relationships'
    ct='http://schemas.openxmlformats.org/package/2006/content-types'
    with ZipFile(path) as archive:parts={name:archive.read(name) for name in archive.namelist()}
    relationships=ET.fromstring(parts['word/_rels/document.xml.rels'])
    # Preserve Word's namespace declarations: mc:Ignorable contains prefix names
    # that ElementTree would otherwise discard during a whole-document rewrite.
    document=parts['word/document.xml'].decode()
    if 'xmlns:w=' not in document or 'xmlns:r=' not in document:raise ValueError('Unexpected Word namespace prefixes')
    types=ET.fromstring(parts['[Content_Types].xml'])
    embedded=set()
    for relation in relationships:
        if relation.get('Type')==r+'/image' and relation.get('TargetMode')=='External':
            source=Path(unquote(urlsplit(relation.get('Target')).path)).resolve()
            if not source.is_relative_to(FIGURES.resolve()):raise ValueError('Unexpected image source')
            target=f'media/v13-{len(embedded)+1}.png'
            parts['word/'+target]=source.read_bytes()
            relation.set('Target',target);relation.attrib.pop('TargetMode',None)
            embedded.add(relation.get('Id'))
    for identifier in embedded:
        document=document.replace(f'r:link="{identifier}"',f'r:embed="{identifier}"')
    def keep_row(match):
        row=match[0]
        if '<w:cantSplit' not in row:
            if '<w:trPr>' in row:row=row.replace('<w:trPr>','<w:trPr><w:cantSplit/>',1)
            elif '<w:trPr/>' in row:row=row.replace('<w:trPr/>','<w:trPr><w:cantSplit/></w:trPr>',1)
            else:row=row.replace('<w:tr>','<w:tr><w:trPr><w:cantSplit/></w:trPr>',1)
        return row
    document=re.sub(r'<w:tr>.*?</w:tr>',keep_row,document,flags=re.S)
    if not any(item.get('Extension')=='png' for item in types):
        ET.SubElement(types,'{'+ct+'}Default',{'Extension':'png','ContentType':'image/png'})
    ids={entry.get('Id') for entry in relationships};number=1
    while f'rId{number}' in ids:number+=1
    identifier=f'rId{number}'
    ET.SubElement(relationships,'{'+rel+'}Relationship',{'Id':identifier,'Type':r+'/footer','Target':'design-footer.xml'})
    document=re.sub(r'<w:footerReference\b[^>]*/>','',document)
    document=re.sub(r'(<w:sectPr\b[^>]*>)',lambda match:match[0]+f'<w:footerReference w:type="default" r:id="{identifier}"/>',document)
    footer=f'''<w:ftr xmlns:w="{w}"><w:p><w:pPr><w:jc w:val="center"/></w:pPr>
        <w:r><w:rPr><w:sz w:val="18"/></w:rPr><w:t>CDVR-SDS-0001-V1.3　·　</w:t></w:r>
        <w:fldSimple w:instr="PAGE"><w:r><w:t>1</w:t></w:r></w:fldSimple></w:p></w:ftr>'''
    ET.SubElement(types,'{'+ct+'}Override',{'PartName':'/word/design-footer.xml','ContentType':'application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml'})
    parts['word/document.xml']=document.encode()
    parts['word/design-footer.xml']=footer.encode()
    ET.register_namespace('',rel)
    parts['word/_rels/document.xml.rels']=ET.tostring(relationships,encoding='utf-8',xml_declaration=True)
    ET.register_namespace('',ct)
    parts['[Content_Types].xml']=ET.tostring(types,encoding='utf-8',xml_declaration=True)
    with ZipFile(path,'w',ZIP_DEFLATED) as archive:
        for name,value in parts.items():archive.writestr(name,value)


def main():
    from markdown_it import MarkdownIt
    FIGURES.mkdir(parents=True,exist_ok=True)
    asyncio.run(rasterize(make_diagrams()))
    screenshot=Path('/tmp/vivideo-design-v1.3.png')
    if not screenshot.exists():raise SystemExit('请先运行 tests/browser_design_alignment.py 生成隔离数据页面截图')
    shutil.copy2(screenshot,FIGURES/'conversation.png')
    renderer=MarkdownIt('commonmark').enable('table')
    def render_image(tokens,index,options,env):
        from PIL import Image
        token=tokens[index]
        source=(HERE/token.attrGet('src')).resolve()
        if not source.is_file():raise ValueError(f'图片不存在：{source.name}')
        with Image.open(source) as picture:height=round(640*picture.height/picture.width)
        return f'<img src="{source.as_uri()}" alt="{escape(token.content)}" width="640" height="{height}"/>'
    renderer.renderer.rules['image']=render_image
    # Word references use document titles; avoid embedding personal local file URLs.
    renderer.renderer.rules['link_open']=lambda *args:''
    renderer.renderer.rules['link_close']=lambda *args:''
    source=(HERE/'system-design-v1.3.md').read_text()
    body=renderer.render(source[source.index('## 1 引言'):])
    toc=''.join(f'<p>{index}　{title}</p>' for index,title in enumerate(['引言','系统架构','配置项描述','运行设计','数据设计','用户界面设计','容错设计','质量属性设计','复用及重要模块分析','系统需求与系统设计对应表'],1))
    html=f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>{TITLE}</title><style>
        @page{{size:A4;margin:2cm}}body{{font-family:'Noto Sans CJK SC','Microsoft YaHei',sans-serif;font-size:10.5pt;line-height:1.55;color:#172c23}}
        h1{{font-size:23pt;text-align:center}}h2{{font-size:17pt;page-break-before:always}}h3{{font-size:12pt;color:#234f3d}}
        table{{width:100%;border-collapse:collapse;table-layout:fixed;font-size:9pt}}th,td{{border:1px solid #a6b9ad;padding:5px;vertical-align:top;word-wrap:break-word}}th{{background:#e8f0eb}}
        tr{{page-break-inside:avoid}}img{{max-width:100%;height:auto}}code{{font-size:9pt;word-wrap:break-word}}pre{{white-space:pre-wrap;font-size:9pt}}
        .cover{{text-align:center;padding-top:120px}}.cover p{{margin:22px 0}}
        </style></head><body><div class="cover"><p>文档编号：CDVR-SDS-0001-V1.3</p><h1>基于 LLM 与用户偏好建模的<br>对话式视频推荐系统</h1><p style="font-size:20pt">系统设计说明书 V1.3</p><p>问题求解实战课程</p><p>二〇二六年十一月十八日</p><p>实现对齐版 · 应用版本 0.1.0</p></div><h2>目录</h2>{toc}{body}</body></html>'''
    with tempfile.TemporaryDirectory(prefix='vivideo-design-export-') as folder:
        folder=Path(folder);input_file=folder/(TITLE+'.html');input_file.write_text(html)
        subprocess.run(['libreoffice','--headless',f'-env:UserInstallation={(folder/"profile").as_uri()}',
                        '--convert-to','docx:Office Open XML Text','--outdir',str(DOCS),str(input_file)],check=True)
    output=DOCS/(TITLE+'.docx')
    if not output.exists():raise SystemExit('Word 导出未生成预期文件')
    finish_document(output)
    with ZipFile(output) as archive:
        for name in archive.namelist():
            if name.endswith(('.xml','.rels')):
                ET.fromstring(archive.read(name))
                if b'file:///' in archive.read(name):raise ValueError('Word contains a local authoring path')
        document=archive.read('word/document.xml').decode()
        prefixes=set(re.findall(r'xmlns:([\w]+)=',document))
        for names in re.findall(r'\b\w+:Ignorable="([^"]+)"',document):
            if not set(names.split())<=prefixes:raise ValueError('Unbound Word compatibility namespace')
    print(f'Exported {output.name}; original V1.2 is unchanged.')


if __name__=='__main__':main()
