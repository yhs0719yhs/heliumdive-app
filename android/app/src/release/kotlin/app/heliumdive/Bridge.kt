package app.heliumdive

import android.content.Context
import app.heliumdive.core.Agy

/** Only the test build has one. */
fun bridge(@Suppress("UNUSED_PARAMETER") context: Context): (() -> Agy)? = null
