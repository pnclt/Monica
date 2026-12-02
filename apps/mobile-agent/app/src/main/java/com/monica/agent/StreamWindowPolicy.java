package com.monica.agent;
import java.util.List;

/** Pure window-snapshot policy. Unknown transitions never authorize a frame. */
final class StreamWindowPolicy {
    static final int APPLICATION=1,INPUT_METHOD=2,SYSTEM=3;
    enum State { SAFE, UNKNOWN, BLOCKED }
    static final class Window {
        final int type;final String pkg;final boolean active,focused,inBar;
        Window(int type,String pkg,boolean active,boolean focused,boolean inBar) { this.type=type;this.pkg=pkg;this.active=active;this.focused=focused;this.inBar=inBar; }
    }
    static State assess(String target,String own,boolean ownImeBound,List<Window> windows) {
        boolean confirmed=false,unknown=false;
        for(Window w:windows) {
            if(w.type==APPLICATION) {
                if(w.pkg==null||w.pkg.isEmpty()) { unknown=true;continue; }
                if(!target.equals(w.pkg))return State.BLOCKED;
                if(w.active||w.focused)confirmed=true;
            }else if(w.type==INPUT_METHOD) {
                // A missing IME root is acceptable only when our own visible IME has a live target editor.
                if(ownImeBound&&(w.pkg==null||own.equals(w.pkg)))continue;
                if(w.pkg==null||own.equals(w.pkg))unknown=true;else return State.BLOCKED;
            }else if(w.type==SYSTEM&&w.inBar&&!w.active&&!w.focused)continue;
            else return State.BLOCKED;
        }
        return confirmed&&!unknown?State.SAFE:State.UNKNOWN;
    }
    static final class Transition {
        private long since=-1;
        boolean pending(long now) { if(since<0)since=now;return now-since<500; }
        void clear() { since=-1; }
    }
}
