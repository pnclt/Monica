package com.monica.agent;

import android.content.Context;
import android.graphics.Color;
import android.view.View;
import android.widget.*;

final class Ui {
    static int dp(Context c,int value) { return Math.round(value*c.getResources().getDisplayMetrics().density); }
    static LinearLayout column(Context c) { LinearLayout v=new LinearLayout(c);v.setOrientation(LinearLayout.VERTICAL);v.setPadding(dp(c,20),dp(c,16),dp(c,20),dp(c,20));return v; }
    static TextView text(Context c,String text,int size) { TextView v=new TextView(c);v.setText(text);v.setTextSize(size);v.setTextColor(Color.rgb(28,36,54));v.setPadding(0,dp(c,7),0,dp(c,7));return v; }
    static Button button(Context c,LinearLayout parent,String title,View.OnClickListener listener) { Button b=new Button(c);b.setText(title);b.setAllCaps(false);b.setOnClickListener(listener);parent.addView(b,new LinearLayout.LayoutParams(-1,-2));return b; }
}
