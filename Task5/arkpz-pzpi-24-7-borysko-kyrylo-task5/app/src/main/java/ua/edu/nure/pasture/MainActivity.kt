package ua.edu.nure.pasture

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.lifecycle.viewmodel.compose.viewModel
import ua.edu.nure.pasture.ui.AuthViewModel
import ua.edu.nure.pasture.ui.PastureApp

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent { PastureApp(viewModel<AuthViewModel>()) }
    }
}
