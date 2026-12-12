"""Відтворювана A4-компоновка UML-моделі 01-use-cases.puml.

Запуск із каталогу Task2: .venv/Scripts/python.exe diagrams/export-use-cases.py
Потрібен Pillow, який уже використовується проєктом. PlantUML перевіряється
окремо; цей скрипт компонуватиме його модель для друку, а не змінюватиме API.
SVG та PNG створюються з однієї сцени, без сторонніх картинок або вебзапитів.
Звичайний автоматичний рендер PlantUML має іншу компоновку.
"""
from __future__ import annotations

import hashlib
import html
import json
import math
from pathlib import Path
import re
import textwrap

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'diagrams/01-use-cases.puml'
OUT = ROOT / '.audit-local/diagrams'
W, H, SCALE = 1400, 960, 3
INK, EDGE = '#233444', '#708798'
FONT = Path('C:/Windows/Fonts/arial.ttf')
BOLD = Path('C:/Windows/Fonts/arialbd.ttf')


def main():
    source = SOURCE.read_text(encoding='utf-8')
    cases = dict((a, t.replace(r'\n', '\n')) for t, a in re.findall(r'usecase "([^"]+)" as (\w+)', source))
    ids = sorted(re.findall(r'^UC-(\d\d)\b', '\n'.join(cases.values()), re.M))
    assert ids == [f'{i:02}' for i in range(1, 19)], ids
    assert len(cases) == 22  # 18 поточних і 4 раніше погоджені майбутні.
    actors = dict((a, t.replace(r'\n', '\n')) for t, a in re.findall(r'actor "([^"]+)" as (\w+)', source))
    assert set(actors) == {'Member', 'Admin', 'Android', 'Station', 'LLM'}
    associations = re.findall(r'^(\w+) -\[norank\]- (\w+)(?: : (.*))?$', source, re.M)
    includes = re.findall(r'^(\w+) \.\w+\.> (\w+) : <<include>>$', source, re.M)
    extends = re.findall(r'^(\w+) \.\w+\.> (\w+) : <<extend>>\\n\[([^\]]+)\]$', source, re.M)
    assert set(includes) == {('Ingest', 'VerifyOrigin'), ('Ingest', 'Dedupe'), ('Issue', 'History')}
    assert extends == [('Recovery', 'Ingest', 'recovery_mode=true')]
    assert re.search(r'^Admin -\[norank\]-\|> Member$', source, re.M)
    assert ('Android', 'SyncPull', '') in associations
    assert ('Android', 'TelemetryPull', '') in associations
    assert 'A25' in cases['TelemetryPull'] and 'A20' not in cases['TelemetryPull']
    assert ('Plan', 'LLM', '') in associations
    assert not any('LLM' in (a, b) and 'Analytics' in (a, b) for a, b, _ in associations)

    OUT.mkdir(parents=True, exist_ok=True)
    image = Image.new('RGB', (W*SCALE, H*SCALE), 'white')
    draw = ImageDraw.Draw(image)
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
           '<title>UML: прецеденти серверної частини</title>',
           '<desc>18 прецедентів ЛБ №2, чотири майбутні сценарії ЛБ №3; джерело 01-use-cases.puml.</desc>',
           '<rect width="100%" height="100%" fill="white"/>']
    fonts = {}
    def font(size, bold=False):
        key = (size, bold)
        if key not in fonts:
            fonts[key] = ImageFont.truetype(str(BOLD if bold else FONT), round(size*SCALE))
        return fonts[key]

    def line(points, color=EDGE, width=1.2, dashed=False, head=None, ident=''):
        pts = [(x*SCALE, y*SCALE) for x, y in points]
        if not dashed:
            draw.line(pts, fill=color, width=max(1, round(width*SCALE)), joint='curve')
        else:
            for (x0,y0),(x1,y1) in zip(pts, pts[1:]):
                length = math.hypot(x1-x0,y1-y0)
                for start in range(0, math.ceil(length), 8*SCALE):
                    end = min(start+4*SCALE, length)
                    if length:
                        draw.line([(x0+(x1-x0)*start/length,y0+(y1-y0)*start/length),
                                   (x0+(x1-x0)*end/length,y0+(y1-y0)*end/length)],fill=color,width=max(1,round(width*SCALE)))
        attr = ' stroke-dasharray="4 4"' if dashed else ''
        svg.append(f'<polyline data-uml="{html.escape(ident)}" points="'+ ' '.join(f'{x},{y}' for x,y in points)+f'" fill="none" stroke="{color}" stroke-width="{width}"{attr}/>')
        if head:
            x,y=points[-1]; x0,y0=points[-2]; angle=math.atan2(y-y0,x-x0)
            length=12 if head=='generalization' else 9
            wing=6 if head=='generalization' else 4
            back=(x-length*math.cos(angle),y-length*math.sin(angle))
            a=(back[0]+wing*math.sin(angle),back[1]-wing*math.cos(angle))
            b=(back[0]-wing*math.sin(angle),back[1]+wing*math.cos(angle))
            if head=='generalization':
                draw.polygon([(x*SCALE,y*SCALE),(a[0]*SCALE,a[1]*SCALE),(b[0]*SCALE,b[1]*SCALE)],fill='white',outline=color,width=3)
                svg.append(f'<polygon points="{x},{y} {a[0]},{a[1]} {b[0]},{b[1]}" fill="white" stroke="{color}"/>')
            else:
                line([a,(x,y),b],color,width)

    def rect(x,y,w,h,fill='white',stroke='#9AADB9',radius=5):
        draw.rounded_rectangle((x*SCALE,y*SCALE,(x+w)*SCALE,(y+h)*SCALE),radius=radius*SCALE,fill=fill,outline=stroke,width=3)
        svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" fill="{fill}" stroke="{stroke}"/>')

    def text(x,y,value,size=17,bold=False,anchor='middle',color=INK):
        assert 0 <= x <= W and 0 <= y <= H
        extent=draw.textbbox((x*SCALE,y*SCALE),value,font=font(size,bold),anchor='mm' if anchor=='middle' else 'lm')
        assert extent[0]>=0 and extent[1]>=0 and extent[2]<=W*SCALE and extent[3]<=H*SCALE, (value,extent)
        draw.text((x*SCALE,y*SCALE),value,font=font(size,bold),fill=color,anchor='mm' if anchor=='middle' else 'lm')
        svg.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" dominant-baseline="central" font-family="Arial, sans-serif" font-size="{size}" font-weight="{700 if bold else 400}" fill="{color}">{html.escape(value)}</text>')

    def multiline(x,y,lines,size=17,bold=False,step=None):
        step=step or size*1.14
        for i,value in enumerate(lines):
            text(x,y+(i-(len(lines)-1)/2)*step,value,size,bold)

    # Розміри елементів у спільній системі координат SVG/PNG.
    boxes={
      'Login':(400,181,350,45), 'ReadRegistry':(400,237,350,49),
      'WriteRegistry':(400,299,350,57), 'Deploy':(400,363,350,60),
      'Ingest':(770,194,220,54), 'VerifyOrigin':(1080,194,250,80),
      'Recovery':(770,282,270,80), 'Dedupe':(1080,282,250,70),
      'ReadMeasurements':(770,362,250,62), 'TelemetryPull':(1075,358,270,70),
      'Inspection':(400,466,350,49), 'Photo':(400,524,350,49),
      'Issue':(300,594,175,70), 'History':(508,594,175,70), 'ReadHistory':(400,654,350,40),
      'SyncPush':(920,470,480,60), 'SyncPull':(920,545,480,60), 'Access':(920,620,480,60),
      'Analytics':(325,765,225,60), 'Plan':(580,765,225,60),
      'Accounts':(835,765,225,75), 'Operations':(1090,765,245,75),
    }
    def port(alias,side):
        x,y,w,h=boxes[alias]
        return {'w':(x-w/2,y),'e':(x+w/2,y),'n':(x,y-h/2),'s':(x,y+h/2)}[side]
    text(700,25,'UML: діаграма прецедентів серверної частини',22,True)
    rect(180,55,1060,770,stroke='#738B9B')
    text(710,77,'Серверна частина — межа проєктованої системи',18,True)
    text(710,108,'ЛБ №2 • Реалізовано 47 операцій A01–A47',17,True)
    for x,y,w,h,title in [(200,130,400,265,'Реєстр і вхід'),(620,130,600,265,'Телеметрія'),
                            (200,415,400,265,'Огляди та проблеми'),(620,415,600,265,'Офлайн-синхронізація')]:
        rect(x,y,w,h,'#F7FAFC')
        text(x+14,y+17,title,17,True,'start')
    rect(200,700,1020,105,'#F0F2F4')
    text(710,716,'ЛБ №3 • Майбутнє: поза реалізацією ЛБ №2',17,True)

    # Кожний маршрут тут відповідає одній асоціації джерела, без додаткових UML-вузлів.
    left_actor={'Member':(100,177),'Admin':(100,301),'Android':(100,616)}
    routes={}
    for a,b,_ in associations:
        if a=='Member':
            if b in ['Login','ReadRegistry','Inspection','Photo','Issue','ReadHistory']:
                end=port(b,'w'); routes[(a,b)]=[left_actor[a],(155,202),(155,end[1]),end]
            elif b=='ReadMeasurements':
                routes[(a,b)]=[left_actor[a],(161,202),(161,404),(611,404),(611,362),port(b,'w')]
            elif b in ['SyncPull','TelemetryPull']:
                end=port(b,'w')
                if b=='SyncPull': routes[(a,b)]=[left_actor[a],(149,202),(149,690),(627,690),(627,end[1]),end]
                else: routes[(a,b)]=[left_actor[a],(143,202),(143,399),(939,399),(939,end[1]),end]
            elif b in ['Analytics','Plan']:
                end=port(b,'s'); routes[(a,b)]=[left_actor[a],(137,202),(137,816),(end[0],816),end]
        elif a=='Admin':
            if b in ['WriteRegistry','Deploy']:
                end=port(b,'w'); routes[(a,b)]=[left_actor[a],(169,326),(169,end[1]),end]
            elif b=='Recovery':
                routes[(a,b)]=[left_actor[a],(172,326),(172,408),(617,408),(617,282),port(b,'w')]
            else:
                end=port(b,'s'); routes[(a,b)]=[left_actor[a],(165,326),(165,820),(end[0],820),end]
        elif a=='Android':
            end=port(b,'w')
            y=686 if b=='SyncPush' else 691 if b=='SyncPull' else 696
            if b=='TelemetryPull':
                routes[(a,b)]=[left_actor[a],(128,641),(128,410),(948,410),(948,end[1]),end]
            elif b=='Ingest':
                routes[(a,b)]=[left_actor[a],(133,641),(133,685),(605,685),(605,194),end]
            else: routes[(a,b)]=[left_actor[a],(139,641),(139,y),(633, y),(633,end[1]),end]
        elif (a,b)==('Ingest','Station'):
            routes[(a,b)]=[port(a,'n'),(770,123),(1282,123),(1282,169),(1323,169)]
        elif (a,b)==('Plan','LLM'):
            routes[(a,b)]=[port(a,'s'),(580,811),(1275,811),(1275,740),(1323,740)]
        else:
            raise ValueError(f'Неописана асоціація: {a}, {b}')
    assert len(routes)==len(associations)
    for (a,b),points in routes.items(): line(points,ident=f'association:{a}:{b}')
    line([(87,276),(87,253)],head='generalization',ident='generalization:Admin:Member')
    line([port('Ingest','e'),port('VerifyOrigin','w')],dashed=True,head='include',ident='include:Ingest:VerifyOrigin')
    line([port('Ingest','s'),(770,239),(1080,239),port('Dedupe','n')],dashed=True,head='include',ident='include:Ingest:Dedupe')
    line([port('Recovery','n'),port('Ingest','s')],dashed=True,head='extend',ident='extend:Recovery:Ingest')
    line([port('Issue','e'),port('History','w')],dashed=True,head='include',ident='include:Issue:History')

    labels=[]
    for alias,(x,y,w,h) in boxes.items():
        future=not cases[alias].startswith('UC-')
        size=15.5 if future else 16 if alias in ['Issue','History','VerifyOrigin','TelemetryPull','Recovery','Dedupe','ReadMeasurements'] else 17
        # Довгі назви переносяться без втрати слів/ідентифікаторів.
        step=size*1.1
        # Читабельність перевіряється геометрією: кожний рядок має лишатися всередині еліпса.
        metrics=font(size)
        for maxchars in range(50,13,-1):
            lines=textwrap.wrap(cases[alias].replace('\n',' '),maxchars,break_long_words=False,break_on_hyphens=False)
            fits=True
            for i,value in enumerate(lines):
                dy=(i-(len(lines)-1)/2)*step
                available=w*math.sqrt(max(0,1-((abs(dy)+size*.38)/(h/2))**2))-8
                if draw.textlength(value,font=metrics)/SCALE > available:
                    fits=False
            if fits: break
        else:
            raise ValueError(f'Текст не вміщується: {alias}')
        fill='#F7F7F8' if future else '#E5EFF4'
        draw.ellipse(((x-w/2)*SCALE,(y-h/2)*SCALE,(x+w/2)*SCALE,(y+h/2)*SCALE),fill=fill,outline='#7E98A8',width=3)
        svg.append(f'<g data-usecase="{alias}"><ellipse cx="{x}" cy="{y}" rx="{w/2}" ry="{h/2}" fill="{fill}" stroke="#7E98A8"/>')
        multiline(x,y,lines,size,step=step)
        svg.append('</g>')
        labels.append({'alias':alias,'font_px':size,'lines':lines})

    for name,cx,cy in [
      ('Member',87,177),('Admin',87,301),('Android',87,616),
      ('Station',1336,169),('LLM',1336,740)]:
        lines=[]
        for paragraph in actors[name].splitlines():
            lines.extend(textwrap.wrap(paragraph,20 if cx<200 else 16,break_long_words=False,break_on_hyphens=False))
        svg.append(f'<g data-actor="{name}">')
        draw.ellipse(((cx-7)*SCALE,(cy-25)*SCALE,(cx+7)*SCALE,(cy-11)*SCALE),fill='#E5EFF4',outline=EDGE,width=3)
        svg.append(f'<circle cx="{cx}" cy="{cy-18}" r="7" fill="#E5EFF4" stroke="{EDGE}"/>')
        line([(cx,cy-11),(cx,cy+12)]); line([(cx-13,cy),(cx+13,cy)])
        line([(cx-12,cy+27),(cx,cy+12),(cx+12,cy+27)])
        label_y=cy+45+(len(lines)-1)*9
        label_width=max(draw.textlength(value,font=font(15))/SCALE for value in lines)+4
        rect(cx-label_width/2,label_y-len(lines)*9,label_width,len(lines)*18,'white','white',0)
        multiline(cx,label_y,lines,15,step=18)
        svg.append('</g>')
    # Підписи на білому тлі не губляться серед асоціацій.
    for x,y,label in [(925,184,'«include»'),(970,231,'«include»'),(714,236,'«extend»'),(405,580,'«include»')]:
        width=draw.textlength(label,font=font(14))/SCALE+6
        rect(x-width/2,y-9,width,18,'white','white',0)
        text(x,y,label,14)
    text(1054,116,'HTTPS',13)

    rect(180,844,1060,105,'#F7FAFC')
    notes_left=[
      'UC-15: чинне членство/роль або окремий токен станції.',
      'Зміна/вилучення оглядів і фото — автор або admin.',
      'Статус проблеми — учасник; реєстр і recovery — лише admin.',
      'Android: права учасника та станцій його господарства;',
      'підписаний BLE-пакет через HTTPS. ESP32: лише власні виміри.',
    ]
    notes_right=[
      'UC-17: recovery_mode=true, cutoff та історичний інтервал.',
      'Відкликаний ключ забороняє нове приймання.',
      'A45: повтори й base_version; фото/телеметрія — окремо.',
      'A46 + A25: спільна W; дочитати (ingest_revision,id) до W.',
      'Курсори незалежні; виміри не копіюються у farm_changes.',
    ]
    for column,x in [(notes_left,196),(notes_right,730)]:
        for i,note in enumerate(column): text(x,856+i*15,note,14,anchor='start')
    text(196,936,'БД — не актор. include/extend — не часова послідовність; повторні include до UC-15 згорнуто.',14,anchor='start')
    svg.append('</svg>')
    svg_path=OUT/'01-use-cases.svg'
    svg_path.write_text('\n'.join(svg)+'\n',encoding='utf-8')
    png_path=OUT/'01-use-cases.png'
    image.save(png_path,dpi=(300,300))
    # Контрольний аркуш A4, 297×210 мм, 300 dpi, поля приблизно 10 мм.
    sheet=Image.new('RGB',(3508,2480),'white')
    factor=min((3508-236)/image.width,(2480-236)/image.height)
    scaled=image.resize((round(image.width*factor),round(image.height*factor)),Image.Resampling.LANCZOS)
    sheet.paste(scaled,((3508-scaled.width)//2,(2480-scaled.height)//2))
    sheet.save(OUT/'01-use-cases-a4-preview.png',dpi=(300,300))
    result={'source_sha256':hashlib.sha256(SOURCE.read_bytes()).hexdigest(),'current_usecases':18,'future_usecases':4,
      'actors':len(actors),'associations':len(associations),'includes':includes,'extends':extends,
      'png_pixels':list(image.size),'svg_viewbox':[W,H],
      'a4_preview_pixels':list(sheet.size),'a4_case_font_pt_min':round(16*SCALE*factor*72/300,2),
      'layout':'fixed SVG/PNG scene from PlantUML model; automatic PlantUML layout differs', 'labels':labels}
    (OUT/'01-use-cases-validation.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k!='labels'},ensure_ascii=True,indent=2))


if __name__=='__main__': main()
