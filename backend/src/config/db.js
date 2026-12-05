const mongoose = require('mongoose');

let memoryServer = null;

async function connectDB() {
  const uri = process.env.MONGODB_URI || 'mongodb://127.0.0.1:27017/timemark';
  mongoose.set('strictQuery', true);

  try {
    await mongoose.connect(uri, { serverSelectionTimeoutMS: 2500 });
    console.log(`[DB] Connected to MongoDB: ${uri}`);
    return { isInMemory: false };
  } catch (err) {
    console.warn(`[DB] Local MongoDB unavailable (${err.message}). Starting embedded mongodb-memory-server...`);
    const { MongoMemoryServer } = require('mongodb-memory-server');
    memoryServer = await MongoMemoryServer.create();
    const memUri = memoryServer.getUri();
    await mongoose.connect(memUri);
    console.log(`[DB] Connected to embedded MongoDB: ${memUri}`);
    return { isInMemory: true };
  }
}

module.exports = connectDB;
