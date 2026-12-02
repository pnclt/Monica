package com.monica.agent;
import android.content.*;

/** Package updates may restore explicitly enabled Relay networking; never start projection or a phone task. */
public final class PackageReplacedReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context context,Intent intent) { if(Intent.ACTION_MY_PACKAGE_REPLACED.equals(intent.getAction()))RelayConnectionIntent.restoreIfEnabled(context); }
}
