package com.monica.agent;

import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.StateListDrawable;
import android.view.View;
import android.widget.*;

final class Ui {
    static int dp(Context c,int value) { return Math.round(value*c.getResources().getDisplayMetrics().density); }
    static LinearLayout column(Context c) { LinearLayout v=new LinearLayout(c);v.setOrientation(LinearLayout.VERTICAL);v.setPadding(dp(c,20),dp(c,16),dp(c,20),dp(c,20));return v; }
    static TextView text(Context c,String text,int size) { TextView v=new TextView(c);v.setText(text);v.setTextSize(size);v.setTextColor(Color.rgb(28,36,54));v.setPadding(0,dp(c,7),0,dp(c,7));return v; }
    static Button button(Context c,LinearLayout parent,String title,View.OnClickListener listener) { Button b=new Button(c);b.setText(title);b.setAllCaps(false);b.setOnClickListener(listener);parent.addView(b,new LinearLayout.LayoutParams(-1,-2));return b; }
    static final int PURPLE=Color.rgb(104,85,213),GREEN=Color.rgb(31,119,84);
    static GradientDrawable rounded(Context c,int color,int border) { GradientDrawable d=new GradientDrawable();d.setColor(color);d.setCornerRadius(dp(c,14));if(border!=0)d.setStroke(dp(c,1),border);return d; }
    static LinearLayout card(Context c,LinearLayout parent) { LinearLayout card=column(c);card.setPadding(dp(c,16),dp(c,12),dp(c,16),dp(c,16));card.setBackground(rounded(c,Color.WHITE,0));LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,-2);p.setMargins(0,dp(c,12),0,dp(c,6));parent.addView(card,p);return card; }
    static Button productButton(Context c,LinearLayout parent,String title,int kind,View.OnClickListener listener) { Button b=new Button(c);b.setText(title);b.setAllCaps(false);b.setTextSize(16);b.setTypeface(null,Typeface.BOLD);b.setMinWidth(0);b.setMinimumHeight(dp(c,52));b.setPadding(dp(c,16),dp(c,10),dp(c,16),dp(c,10));b.setElevation(0);styleButton(c,b,kind);b.setOnClickListener(listener);LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,-2);p.setMargins(0,dp(c,9),0,dp(c,3));parent.addView(b,p);return b; }
    static void styleButton(Context c,Button b,int kind) { int color=kind==0?PURPLE:kind==2?Color.rgb(255,242,244):Color.WHITE;int ink=kind==0?Color.WHITE:kind==2?Color.rgb(176,58,77):PURPLE;StateListDrawable states=new StateListDrawable();states.addState(new int[]{-android.R.attr.state_enabled},rounded(c,Color.rgb(214,208,242),0));states.addState(new int[]{android.R.attr.state_pressed},rounded(c,kind==0?Color.rgb(83,66,177):Color.rgb(241,238,251),0));states.addState(new int[]{},rounded(c,color,kind==1?Color.rgb(225,221,243):0));b.setBackground(states);b.setTextColor(ink); }
    static Button primary(Context c,LinearLayout parent,String title,View.OnClickListener listener) { return productButton(c,parent,title,0,listener); }
    static Button secondary(Context c,LinearLayout parent,String title,View.OnClickListener listener) { return productButton(c,parent,title,1,listener); }
    static Button danger(Context c,LinearLayout parent,String title,View.OnClickListener listener) { return productButton(c,parent,title,2,listener); }
    static TextView link(Context c,LinearLayout parent,String title,View.OnClickListener listener) { TextView v=text(c,title,13);v.setTextColor(PURPLE);v.setPadding(0,dp(c,14),0,dp(c,10));v.setOnClickListener(listener);parent.addView(v);return v; }
    static void permissionState(Context c,Button button,String name,boolean granted) { button.setText((granted?"✓ ":"○ ")+name+"  "+(granted?"已开启 · 管理":"中文输入".equals(name)?"待选择 · 设置":"待开启 · 授权"));button.setTextSize(15);button.setTextColor(granted?GREEN:PURPLE);button.setTypeface(null,Typeface.NORMAL);button.setBackground(rounded(c,granted?Color.rgb(241,250,245):Color.rgb(248,246,255),0)); }
    static void productField(Context c,EditText v) { v.setTextSize(16);v.setPadding(dp(c,14),dp(c,12),dp(c,14),dp(c,12));v.setBackground(rounded(c,Color.rgb(249,248,253),Color.rgb(223,218,240)));LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,-2);p.setMargins(0,dp(c,12),0,dp(c,10));v.setLayoutParams(p); }
}
