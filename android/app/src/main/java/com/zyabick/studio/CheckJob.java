package com.zyabick.studio;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.util.Log;

/** Once an hour asks YouTube whether uploaded clips are blocked, also when the app is closed. */
public final class CheckJob extends JobService {
    private static final int ID = 1;

    static void plan(Context app) {
        try {
            JobScheduler scheduler = app.getSystemService(JobScheduler.class);
            if (scheduler.getPendingJob(ID) == null)
                scheduler.schedule(new JobInfo.Builder(ID, new ComponentName(app, CheckJob.class))
                        .setPeriodic(60 * 60 * 1000L).setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPersisted(true).build());
        } catch (RuntimeException e) {
            // An extra: the app checks clips while it is open, so it must start without this too.
            Log.w("Zyabick", "Background check is not available", e);
        }
    }

    @Override
    public boolean onStartJob(JobParameters job) {
        Engine.start(this, (url, error) -> {
            if (error != null) jobFinished(job, false);
            // No connection is not a problem: the next hour tries again.
            else Engine.run(() -> Engine.call("check_uploads"), (value, problem) -> jobFinished(job, false));
        });
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters job) {
        return false;
    }
}
