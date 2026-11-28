"""Pixel 6 / Chinese SystemUI check: verify real page descriptions, not acceptance alone."""
import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from bridge import Bridge


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device')
    parser.add_argument('--output',default=str(pathlib.Path(__file__).resolve().parents[1]/'output'/'pixel-paging'))
    args=parser.parse_args()
    bridge=Bridge('adb',args.device,args.output);bridge.select_device()
    checks=[]

    def step(label,action,**kwargs):
        report,_=bridge.run('control',label=label,action=action,samples=1,settle_ms=1100,**kwargs)
        return report

    def page(report,number):
        expected='第 {} 页，共 3 页'.format(number)
        found=any(n['visible_in_screen'] and expected in (n['text']+n['description']) for n in report['snapshot']['nodes'])
        checks.append({'page':number,'passed':found})
        if not found: raise AssertionError('Actual SystemUI page did not become '+expected)

    try:
        home=step('home','home')
        if home['device']['model']!='Pixel 6': raise RuntimeError('This check targets Pixel 6 only.')
        width,height=home['device']['width'],home['device']['height']
        first=step('quick-1','quick-settings');page(first,1)
        def swipe(label,left):
            return step(label,'swipe',x1=int(width*(.79 if left else .18)),y1=int(height*.44),
                        x2=int(width*(.18 if left else .79)),y2=int(height*.44),duration_ms=350)
        page(swipe('quick-2',True),2)
        page(swipe('quick-3',True),3)
        page(swipe('quick-back-2',False),2)
        page(swipe('quick-back-1',False),1)
        step('collapse','collapse')
        home=step('home-for-tap','home')
        targets=[n for n in home['snapshot']['nodes'] if n['visible_in_screen'] and n['text']=='设置']
        if len(targets)!=1: raise RuntimeError('Need exactly one Settings icon on the default Home page.')
        left,top,right,bottom=targets[0]['bounds']
        opened=step('tap-settings','tap',x=(left+right)//2,y=(top+bottom)//2)
        passed=opened['snapshot']['nodes'][0]['package']=='com.android.settings'
        checks.append({'coordinate_tap_opened_settings':passed})
        if not passed: raise AssertionError('Coordinate tap did not open Settings.')
        step('back','back')
    finally:
        bridge.command(['shell','cmd','statusbar','collapse'])
        bridge.command(['shell','input','keyevent','KEYCODE_HOME'])
        bridge.output.mkdir(parents=True,exist_ok=True)
        (bridge.output/'checks.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding='utf8')
    print('PASS: real quick-settings pages 1 -> 2 -> 3 -> 2 -> 1 and Settings coordinate tap')


if __name__=='__main__':
    main()
