import java.util.concurrent.Callable

plugins {
    id("com.google.devtools.ksp") version "2.3.6"
    id("com.android.application") version "9.2.1"
    id("org.jetbrains.kotlin.plugin.compose") version "2.2.10"
}
android {
    namespace = "ua.edu.nure.pasture"
    compileSdk { version = release(36) { minorApiLevel = 1 } }
    defaultConfig {
        applicationId = "ua.edu.nure.pasture"
        minSdk = 26
        targetSdk = 36
        versionCode = 1
        versionName = "0.1.0"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }
    sourceSets["test"].kotlin.directories.add("src/testShared/java")
    sourceSets["androidTest"].kotlin.directories.add("src/testShared/java")
    sourceSets["androidTest"].assets.directories.addAll(listOf("src/test/resources", "schemas"))
    buildTypes { debug { applicationIdSuffix = ".debug" } }
    buildFeatures { compose = true; buildConfig = true }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
kotlin { jvmToolchain(21) }
dependencies {
    implementation(platform("androidx.compose:compose-bom:2025.06.01"))
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-core:1.7.8")
    implementation("androidx.activity:activity-compose:1.10.1")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.9.1")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.9.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
    implementation("androidx.room:room-runtime:2.8.4")
    ksp("androidx.room:room-compiler:2.8.4")
    implementation("androidx.work:work-runtime:2.11.1")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20250517")
    androidTestImplementation("androidx.test:runner:1.7.0")
    androidTestImplementation("androidx.test.ext:junit:1.3.0")
}

// Також запускає JVM-тести напряму на Windows, якщо Gradle Test Worker не стартує.
tasks.register<JavaExec>("checkAuthJvm") {
    group = "verification"
    description = "Run the Android client's JVM tests with JUnit."
    val unitTest = tasks.named<Test>("testDebugUnitTest")
    dependsOn(Callable { unitTest.get().let { it.taskDependencies.getDependencies(it) } })
    classpath = files(Callable { unitTest.get().classpath.files })
    mainClass = "org.junit.runner.JUnitCore"
    args("ua.edu.nure.pasture.AuthTest", "ua.edu.nure.pasture.FarmTest", "ua.edu.nure.pasture.FieldTest", "ua.edu.nure.pasture.SyncTest", "ua.edu.nure.pasture.BleTest")
}

ksp { arg("room.schemaLocation", "$projectDir/schemas") }
